"""Propose data-path edits for a mapped single-rail network.

Use Liberty arcs and the current relay windows to prioritize edits. The
compiler retimes the complete candidate, including its changed pin loads.
"""

from collections import defaultdict
from copy import deepcopy
from itertools import permutations

from . import generic_cost, generic_rewrite as logic, map as mapper, rewrite, sizes


def _pins(kind, pins):
    """Iterate the function-preserving assignments of inputs to pins."""
    base = sizes.BASE.get(kind, kind)
    if base in logic.SHARED:
        # Swapping stacks is legal only as a unit.
        a = (pins["A1"], pins["A2"])
        b = (pins["B1"], pins["B2"])
        for left, right in ((a, b), (b, a)):
            for x in permutations(left):
                for y in permutations(right):
                    yield dict(zip(("A1", "A2", "B1", "B2"), x + y))
    else:
        for order in permutations(pins.values()):
            yield dict(zip(pins, order))


def _late(row):
    return max(row["settled_ps"], row["reset_settled_ps"])


def _slack(design, gates, arrivals):
    """Estimate local slack by following the latest path back from each relay."""
    endpoints = defaultdict(list)
    for cell in design["cells"]:
        if cell["type"] == mapper.RELAY:
            endpoints[cell["stage"]].append(cell["pins"]["D"])
    late = {net: _late(row) for net, row in arrivals.items()}
    slack = {}
    for nets in endpoints.values():
        deadline = max(late[n] for n in nets)
        for net in nets:
            slack[net] = deadline - late[net]
    for net in reversed(gates):
        sources = gates[net][1].values()
        latest = max(late[src] for src in sources)
        for src in sources:
            margin = slack[net] + latest - late[src]
            slack[src] = min(slack.get(src, margin), margin)
    return late, slack


def _delay(lib, kind, pins, arrivals, load):
    """Estimate the last output crossing plus the remaining transition."""
    times = []
    for pin, src, dst in lib.edges[kind]:
        row = arrivals[pins[pin]]
        slew = row["rise_slew_ps" if src else "fall_slew_ps"]
        delay, transition = lib.delay(kind, pin, src, dst, slew, load)
        times.append(_late(row) + delay + .65 * (transition - slew))
    return max(times)


def _pin_moves(gates, lib, arrivals, loads, slack):
    """Rank legal pin permutations by their estimated slack gain."""
    edits = []
    for net, (kind, pins) in gates.items():
        base = sizes.BASE.get(kind, kind)
        if base not in sizes.SIZES:
            continue
        load = loads[net]
        current = _delay(lib, kind, pins, arrivals, load)
        options = _pins(kind, pins)
        best = min(options, key=lambda p: _delay(lib, kind, p, arrivals, load))
        gain = current - _delay(lib, kind, best, arrivals, load)
        if gain > 0:
            edits.append((slack[net] - gain, net, (kind, best)))
    return sorted(edits, key=lambda edit: edit[0])


def sizing_moves(gates, lib, arrivals, loads, slack):
    """Rank drive changes by the slack left after their local timing gain.

    Gates maps output wires to (master, input pins). Return triples of
    adjusted slack in ps, wire name and replacement gate.
    """
    edits = []
    for net, (kind, pins) in gates.items():
        base = sizes.BASE.get(kind, kind)
        if base not in sizes.SIZES:
            continue
        load = loads[net]
        current = _delay(lib, kind, pins, arrivals, load)
        for drive in (base, *sizes.SIZES[base]):
            if drive == kind:
                continue
            gain = current - _delay(lib, drive, pins, arrivals, load)
            # A larger input cap can erase the speedup at the preceding gate.
            # Estimate that penalty at each source with its own timing arcs.
            deltas = defaultdict(float)
            for pin, src in pins.items():
                if src in gates:
                    deltas[src] += lib.caps[drive, pin] - lib.caps[kind, pin]
            penalty = 0
            for src, delta in deltas.items():
                old = _delay(lib, *gates[src], arrivals, loads[src])
                new = _delay(lib, *gates[src], arrivals, loads[src] + delta)
                penalty = max(penalty, new - old)
            gain -= penalty
            if gain > 0:
                edits.append((slack[net] - gain, net, (drive, pins)))
    return sorted(edits, key=lambda edit: edit[0])


def _data(design):
    """Index each static gate by its output wire, treating relays as cuts."""
    gates, cells, relays = {}, {}, {}
    for cell in design["cells"]:
        kind, pins = cell["type"], cell["pins"]
        output = mapper.output_pin(kind)
        net = pins[output]
        if kind == mapper.RELAY:
            relays[net] = cell
        elif cell["name"].startswith("g"):
            cells[net] = cell
            gates[net] = kind, {pin: src for pin, src in pins.items() if pin != output}
    return gates, cells, relays


def _replace(cell, net, gate):
    kind, pins = gate
    cell.update(type=kind, pins={**pins, mapper.output_pin(kind): net})


def _copy(design):
    result = deepcopy(design)
    if "sha256" in result:
        result["sha256"].pop("mapped.v", None)
    return result


def _apply(design, edits):
    result = _copy(design)
    _, cells, _ = _data(result)
    for _, net, gate in edits:
        _replace(cells[net], net, gate)
    return result


def _carry_edit(design, match, mode, late):
    """Change one compressor, keeping every existing relay instance."""
    result = _copy(design)
    gates, cells, relays = _data(result)
    stage = cells[match.carry]["stage"]
    names = {cell["name"] for cell in result["cells"]}
    nets = {net for cell in result["cells"] for net in cell["pins"].values()}
    serial = 0

    def fresh(kind, **pins):
        nonlocal serial
        while f"gaux{serial}" in names or f"naux{serial}" in nets:
            serial += 1
        net = f"naux{serial}"
        cells[net] = dict(name=f"gaux{serial}", stage=stage)
        gates[net] = kind, pins
        serial += 1
        return net

    if mode == "carry_order":
        logic._reassociate(gates, match, late)
    elif mode == "carry_split":
        logic._split(gates, match, fresh)
    else:
        # Move the two-input parity and generate terms before the cut.
        # The two existing relays now carry those terms instead of a and b.
        a, b, _ = match.operands
        stage -= 1
        logic._generate(gates, match, fresh)
        generate = gates[match.carry][1]["A1"]
        pair = match.pair
        cells[pair]["stage"] = stage
        sources = dict(A=relays[a]["pins"]["D"], B=relays[b]["pins"]["D"])
        for net in (pair, generate):
            gates[net] = gates[net][0], sources
        relays[a]["pins"]["D"] = pair
        relays[b]["pins"]["D"] = generate
        total = gates[match.total][1]
        total["A" if total["A"] == pair else "B"] = a
        gates[match.carry][1].update(A1=b, A2=b, B1=a)

    for net, gate in gates.items():
        _replace(cells[net], net, gate)
    ordered = {c["name"]: c for c in (*result["cells"], *cells.values())}
    rewrite.order(result, ordered)
    return result


def _carries(design, gates, relays, late, slack):
    """Look for compressed terms that can replace two private cut wires."""
    graph = logic._graph(gates, design["inputs"])
    outputs = {r["pins"]["D"] for r in relays.values()}
    matches = sorted(logic.compressors(graph, gates, outputs),
                     key=lambda m: min(slack[m.carry], slack[m.total]))
    proposals = {}
    for match in matches:
        a, b, c = match.operands
        if late[c] < max(late[a], late[b]):
            proposals.setdefault("carry_order", match)
        if logic._kind(gates, match.carry) not in logic.SHARED:
            continue
        proposals.setdefault("carry_split", match)
        if all(net in relays and net not in outputs
               and set(graph.successors(net)) == {match.pair, match.carry} for net in (a, b)):
            proposals.setdefault("carry_cut", match)
    for label, match in proposals.items():
        yield label, _carry_edit(design, match, label, late)


def variants(design, *, liberty, limit=8, rc=None):
    """Yield distinct alternatives, preserving launch ports and pulse trees.

    With extracted RC, keep the wire inventory fixed while testing pins and
    drives. A carry split needs a new wire and a fresh estimate.
    """
    if type(limit) is not int or limit < 0:
        raise ValueError("expected a nonnegative variant limit")
    if not limit:
        return
    gates, _, relays = _data(design)
    timing = generic_cost.measure(design, liberty=liberty, rc=rc)
    lib, arrivals, loads = timing.lib, timing.arrivals, timing.loads
    late, slack = _slack(design, gates, arrivals)
    pins = _pin_moves(gates, lib, arrivals, loads, slack)
    sizes_edits = sizing_moves(gates, lib, arrivals, loads, slack)
    count = 0
    for label, edits in (("pins", pins), ("size", sizes_edits[:1]),
                         ("pin", pins[:1] if len(pins) > 1 else []),
                         ("size_alt", sizes_edits[1:2])):
        if edits:
            yield label, _apply(design, edits)
            count += 1
            if count == limit:
                return
    if rc is None:
        for candidate in _carries(design, gates, relays, late, slack):
            yield candidate
            count += 1
            if count == limit:
                return
    for index, edit in enumerate(sizes_edits[2:], 2):
        yield f"size_{index}", _apply(design, [edit])
        count += 1
        if count == limit:
            return
