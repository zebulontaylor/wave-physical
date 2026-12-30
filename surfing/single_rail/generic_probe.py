"""Choose extra calibration words from modeled data transitions.

The challenge supplements the ordinary training and fresh bursts. Its
pool excludes all three reserved streams. Only mapped logic, TT tables
and optional wire loads enter the timing model.
"""

from itertools import pairwise
from math import inf
from random import Random
from typing import NamedTuple

from . import generic_cost, generic_hazards, generic_vectors, map as mapper


def pool(width):
    """Return the candidate pairs as consecutive packed words.

    Small domains can reuse a word across candidates. The four selected
    pairs always use eight distinct words. When possible, leave another
    eight words outside the pool for independent qualification.
    """
    bursts = generic_vectors.word_bursts(width)
    reserved = set().union(*bursts.values())
    available = (1 << width) - len(reserved)
    if available < 8:
        raise ValueError("need eight words outside the reserved bursts")
    if available >= 16:
        available -= 8
    rng = Random(0)
    count = min(512, available * (available - 1))
    if available < 2 * count:
        possible = [word for word in range(1 << width) if word not in reserved]
        rng.shuffle(possible)
        words = possible[:available]
    else:
        drawn = {}
        while len(drawn) < 2 * count:
            word = rng.getrandbits(width)
            if word not in reserved:
                drawn[word] = None
        words = list(drawn)
    # Start with disjoint pairs so greedy selection can always finish.
    pairs = dict.fromkeys(zip(words[::2], words[1::2]))
    while len(pairs) < count:
        a, b = rng.sample(words, 2)
        pairs[a, b] = None
    return tuple(word for pair in pairs for word in pair)


class _Profile(NamedTuple):
    bounds: list
    glitches: list


def _gates(design, timing):
    """Prepare the event model once for the entire candidate pool."""
    gates = [[] for _ in design["banks"]]
    relays = [[] for _ in gates]
    for cell in design["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        stage = cell["stage"]
        output = mapper.output_pin(kind)
        net = pins[output]
        if kind == mapper.RELAY:
            relays[stage].append((pins["D"], net, timing.clocks[name]))
        elif net not in timing.pulses:
            inputs = tuple(pin for pin in pins if pin != output)
            table, triggers = generic_hazards._logic(kind, inputs)
            arcs = [{(src, dst): timing.arcs[name, pin, src, dst]
                     for src in (0, 1) for dst in (0, 1)
                     if (name, pin, src, dst) in timing.arcs} for pin in inputs]
            gates[stage].append((net, [pins[pin] for pin in inputs], table, triggers, arcs))
    return list(zip(gates, relays, strict=True))


def _profile(inputs, banks, launches, first, second):
    """Score first → second at the inputs and both pulse cycles downstream."""
    signals = {}
    for i, net in enumerate(inputs):
        before, after = (first >> i) & 1, (second >> i) & 1
        rise, up, fall, down = launches[net]
        edges = ((rise, up) if after else (fall, down),) if before != after else ()
        signals[net] = [(before, edges)]
    bounds, glitches = [], []
    for stage, (gates, relays) in enumerate(banks):
        extra = set()
        for net, sources, table, triggers, arcs in gates:
            events = [generic_hazards._gate(table, triggers, arcs, row)
                      for row in zip(*(signals[src] for src in sources), strict=True)]
            if any(len(edges) > 1 for _, edges in events):
                extra.add(net)
            signals[net] = events
        glitches.append(extra)
        setup = hold = clear = -inf
        next_bank = {}
        for data, net, (opening, closing) in relays:
            # A downstream signal has two evaluations followed by two
            # resets. Each phase starts from its own settled input state.
            events = signals[data]
            evaluations = events[:2]
            late, early = generic_hazards._window(evaluations, opening, closing)
            if late is not None:
                setup = max(setup, late)
            if stage:
                reset, early = generic_hazards._window(events[2:], opening, closing)
                if reset is not None:
                    clear = max(clear, reset)
            if early is not None:
                hold = max(hold, early)
            if stage + 1 < len(banks):
                bits = [value ^ (len(edges) & 1) for value, edges in evaluations]
                if not stage:
                    bits.insert(0, evaluations[0][0])
                rise, up, fall, down = launches[net]
                next_bank[net] = ([(0, ((rise, up),) if bit else ()) for bit in bits] +
                                  [(bit, ((fall, down),) if bit else ()) for bit in bits])
        signals = next_bank
        bounds.extend((setup, hold))
        if stage:
            bounds.append(clear)
    return _Profile(bounds, glitches)


def _coverage(profiles):
    """Combine the extrema and the set of gates with surviving glitches."""
    limits = [max(values) for values in zip(*(p.bounds for p in profiles), strict=True)]
    gates = [set().union(*sets) for sets in zip(*(p.glitches for p in profiles), strict=True)]
    return _Profile(limits, gates)


def _select(baseline, candidates):
    """Cover new timing extremes and new glitch sites, balancing the banks."""
    covered = _coverage(baseline)
    possible = _coverage([covered, *candidates.values()])
    # Normalize each bound by its observed range. A first transition at
    # a previously quiet boundary earns full credit for that bound.
    spans = []
    for values in zip(*(p.bounds for p in candidates.values()), strict=True):
        finite = [v for v in values if v != -inf]
        spans.append(max(1, max(finite) - min(finite)) if finite else 1)
    counts = [max(1, len(sites)) for sites in possible.glitches]

    def gain(pair):
        sample = candidates[pair]
        timing = sum(1 if old == -inf else (new - old) / span
                     for old, new, span in zip(covered.bounds, sample.bounds, spans, strict=True)
                     if new > old)
        glitches = sum(len(sites - seen) / count for sites, seen, count in
                       zip(sample.glitches, covered.glitches, counts, strict=True))
        return timing + glitches

    selected = []
    remaining = list(candidates)
    for _ in range(4):
        pair = max(remaining, key=gain)
        selected.extend(pair)
        covered = _coverage([covered, candidates[pair]])
        remaining = [p for p in remaining if p[0] not in pair and p[1] not in pair]
    return selected


def challenge(design, *, liberty=None, rc=None):
    """Return four ordered input pairs to supplement calibration.

    Supply extracted wire loads from the same mapping for a routed
    challenge. Omit rc to use the cost model's estimated wiring.
    """
    inputs = design["inputs"]
    width = len(inputs)
    words = pool(width)
    timing = generic_cost._Timing(design, liberty, rc)
    banks = _gates(design, timing)

    def profile(first, second):
        return _profile(inputs, banks, timing.launches, first, second)

    bursts = generic_vectors.word_bursts(width)
    baseline = [profile(a, b) for role in ("training", "fresh") for a, b in pairwise(bursts[role])]
    candidates = {(a, b): profile(a, b) for a, b in zip(words[::2], words[1::2], strict=True)}
    return _select(baseline, candidates)
