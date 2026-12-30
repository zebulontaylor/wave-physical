"""Estimate data windows and activity for a pulsed, single-rail mapping.

Each probe runs to completion. The first bank sees consecutive input
words. Later banks see a rise from all-low relay outputs and a separate
return to all-low, even for repeated words. This model ranks candidates
before routing. It assumes separated waves and ignores partial swings.
"""

from functools import lru_cache

from . import generic_vectors, map as mapper


def probes(width):
    """Keep the ranking probes disjoint from holdout when the width allows it."""
    bursts = generic_vectors.word_bursts(width)
    # For two to four bits, fresh and holdout draw from the same small pool.
    if width <= 4:
        return tuple(bursts["training"])
    return tuple(bursts["training"] + bursts["fresh"])


@lru_cache(maxsize=None)
def _logic(kind, pins):
    """Use the mapper's settled logic once per cell type and pin order."""
    output = mapper.output_pin(kind)
    cell = dict(type=kind, pins={**{pin: pin for pin in pins}, output: output})
    design = dict(inputs=pins, phases=[], cells=[cell])
    table = tuple(mapper.evaluate(design, word, nets=True)[output]
                  for word in range(1 << len(pins)))
    # For simultaneous changes, an input can cause the output edge if it
    # produces that edge after some subset of the other inputs has changed.
    triggers = {}
    for before, old in enumerate(table):
        for after, new in enumerate(table):
            changed = before ^ after
            if old == new or changed.bit_count() < 2:
                continue
            active = set()
            subset = changed
            while subset:
                state = before ^ subset
                if table[state] == new:
                    for pin in range(len(pins)):
                        mask = 1 << pin
                        if subset & mask and table[state ^ mask] == old:
                            active.add(pin)
                subset = (subset - 1) & changed
            triggers[before, after] = tuple(sorted(active))
    return table, triggers


def _gate(table, triggers, arcs, inputs):
    """Merge one probe's input events and cancel pending inertial pulses.

    Each signal holds its starting value and an ordered list of (time, slew)
    pairs. A crossing toggles the bit, so the edge polarity follows from the
    starting value and the number of earlier crossings.
    """
    state = 0
    events = []
    for index, (value, edges) in enumerate(inputs):
        state |= value << index
        for time, _ in edges:
            events.append((time, index))
    initial = table[state]
    if not events:
        return initial, ()
    events.sort()
    edges = []
    pos = 0
    while pos < len(events):
        time, pin = events[pos]
        before = state
        state ^= 1 << pin
        start = pos
        pos += 1
        # A tied input transition changes the gate's state atomically.
        while pos < len(events) and events[pos][0] == time:
            state ^= 1 << events[pos][1]
            pos += 1
        new = table[state]
        if new == table[before]:
            continue
        if edges and edges[-1][0] > time:
            edges.pop()
            continue
        if pos == start + 1:
            delay, slew = arcs[pin][(state >> pin) & 1, new]
        else:
            # Use the latest crossing among the sensitized input pins.
            delay, slew = max(arcs[p][(state >> p) & 1, new] for p in triggers[before, state])
        edges.append((time + delay, slew))
    return initial, edges


def _activity(signals):
    """Count positive, negative and excess crossings across both phases."""
    rises = falls = extra = 0
    for initial, edges in signals:
        count = len(edges)
        rises += (count + 1 - initial) // 2
        falls += (count + initial) // 2
        extra += count - count % 2
    return rises, falls, extra


def _window(signals, opening, closing):
    """Find setup and hold bounds for a single D pin relative to E."""
    latest = earliest = None
    for _, edges in signals:
        for time, slew in edges:
            start = time - .65 * slew
            end = time + .65 * slew
            earliest = start if earliest is None else min(earliest, start)
            latest = end if latest is None else max(latest, end)
    if earliest is not None:
        return latest - opening, closing - earliest
    return None, None


def estimate(design, *, arcs, launches, clocks, words=None):
    """Return one timing and activity record per pulse bank.

    arcs maps (cell name, pin, input bit, output bit) to (delay, slew).
    launches maps each internal relay's X net to (rise, rise slew, fall,
    fall slew) relative to E rise and FAST fall. Optional primary input
    entries use the same fields relative to launch, defaulting to zero
    delay and 18 ps slew. clocks maps each relay name to its E opening
    and closing offsets from the corresponding root edges. All times are
    in ps. Setup, hold and clear exclude the E width and guard. Activity
    includes data cells and relays per probe cycle.
    """
    width = len(design["inputs"])
    words = probes(width) if words is None else tuple(words)
    if not words or any(type(word) is not int or not 0 <= word < 1 << width for word in words):
        raise ValueError("expected packed words within the input width")
    count = len(words)
    # Close the sequence so every probe contributes one complete cycle.
    signals = {}
    for index, net in enumerate(design["inputs"]):
        rise, up, fall, down = launches.get(net, (0, 18, 0, 18))
        edges = (((fall, down),), ((rise, up),))
        bits = [(word >> index) & 1 for word in words]
        signals[net] = [(bits[i - 1], edges[bit] if bits[i - 1] != bit else ())
                        for i, bit in enumerate(bits)]
    banks = [dict(probes=count, rises={}, falls={}, glitches=0,
                  setup_ps=None, hold_ps=None, clear_ps=None) for _ in design["banks"]]
    controls = set(design["phases"] + design["evaluates"])
    for cell in design["cells"]:
        name, kind, pins = cell["name"], cell["type"], cell["pins"]
        stage = cell["stage"]
        bank = banks[stage]
        output = mapper.output_pin(kind)
        net = pins[output]
        if kind == mapper.RELAY:
            data = signals[pins["D"]]
            opening, closing = clocks[name]
            setup, hold = _window(data[:count], opening, closing)
            clear = None
            if stage:
                clear, hold = _window(data[count:], opening, closing)
            for key, bound in (("setup_ps", setup), ("hold_ps", hold), ("clear_ps", clear)):
                if bound is not None and (bank[key] is None or bound > bank[key]):
                    bank[key] = bound
            bits = [initial ^ (len(edges) & 1) for initial, edges in data[:count]]
            bank["rises"][name] = bank["falls"][name] = sum(bits)
            if stage + 1 < len(banks):
                rise, up, fall, down = launches[net]
                signals[net] = ([(0, ((rise, up),) if bit else ()) for bit in bits] +
                                [(bit, ((fall, down),) if bit else ()) for bit in bits])
            continue
        if pins.get("A") in controls:
            controls.add(net)
            continue
        inputs = tuple(pin for pin in pins if pin != output)
        table, triggers = _logic(kind, inputs)
        delays = [{(src, dst): arcs[name, pin, src, dst] for src in (0, 1) for dst in (0, 1)
                   if (name, pin, src, dst) in arcs} for pin in inputs]
        data = [_gate(table, triggers, delays, row)
                for row in zip(*(signals[pins[p]] for p in inputs), strict=True)]
        signals[net] = data
        rises, falls, extra = _activity(data)
        bank["rises"][name] = rises
        bank["falls"][name] = falls
        bank["glitches"] += extra
    for bank in banks:
        for key in ("setup_ps", "hold_ps", "clear_ps"):
            if bank[key] is None:
                bank[key] = 0
        bank["spread_ps"] = bank["setup_ps"] + bank["hold_ps"]
        bank["transitions"] = sum(bank["rises"].values()) + sum(bank["falls"].values())
    return banks
