"""Find low-relay FAST cuts on a mapped combinational graph."""

from math import ceil

import networkx as nx

from . import balance, cut_search, generic_schedule, map as mapper


def path_windows(graph, gates, inputs, outputs, liberty):
    """Return net-to-net windows and gate-path bounds in ps with a relay D load on each output."""
    wires = {n: f"i{n}" for n in inputs}
    pins = dict(wires)
    cells = []
    for net in nx.lexicographical_topological_sort(graph):
        if net not in gates:
            continue
        kind, sources = gates[net]
        name = f"g{net}"
        pin = mapper.output_pin(kind)
        connections = {p: wires[s] for p, s in sources.items()}
        wires[net] = connections[pin] = f"n{net}"
        pins[net] = f"{name}/{pin}"
        cells.append(dict(name=name, type=kind, stage=0, pins=connections))
    for net in outputs:
        cells.append(dict(name=f"l0_{net}", type=mapper.RELAY, stage=0,
                          pins=dict(D=wires[net], X=f"o{net}")))
    design = dict(inputs=[wires[n] for n in inputs], cells=cells)
    timing = balance.graph(design, 0, liberty, generic_schedule.CAP_FF[0])
    # A relay can launch either transition, regardless of the polarity of
    # the transition that reached its D pin in the uncut graph.
    windows = cut_search.propagate(graph, pins, timing, arc_extrema=True)
    # For a bank beginning at head, include the delay of head itself.
    # Each path must start on a gate input, even when its source also
    # drives a different branch that bypasses this bank.
    first = {n: max(arc.late for e in balance.EDGES for arc in timing.inputs[pins[n], e])
             for n in gates}
    gate_paths = {(head, tail): first[head] + late
                  for (head, tail), (_, late) in windows.items() if head in gates}
    return windows, gate_paths


def _budgets(graph, gate_paths, banks):
    """Compare a uniform split with more work before the first pulse relay."""
    order = list(nx.lexicographical_topological_sort(graph))
    paths = {n: [] for n in order}
    for (head, tail), delay in gate_paths.items():
        if head != tail:
            paths[tail].append((head, delay))

    def fits(budget, first_extra):
        stage = {}
        for net in order:
            bank = max((stage[p] for p in graph.predecessors(net)), default=0)
            # Advancing once cuts all overlong paths ending at this gate.
            cap = budget if bank else budget + first_extra
            if any(delay > cap and stage[head] == bank for head, delay in paths[net]):
                bank += 1
            if bank >= banks:
                return False
            stage[net] = bank
        return True

    # Every bank can fit the slowest gate at the lower bound. At the
    # upper bound even the longest path fits in a single bank.
    step = max(1, ceil(max(gate_paths[n, n] for n in graph if graph.in_degree(n))))
    critical = max(step, ceil(max(gate_paths.values())))

    def tightest(first_extra):
        lo, hi = step - 1, critical
        while hi > lo + 1:
            mid = (lo + hi) // 2
            if fits(mid, first_extra):
                hi = mid
            else:
                lo = mid
        return (hi + first_extra,) + (hi,) * (banks - 1)

    # A downstream bank waits for the preceding relay's X to settle and
    # needs time for its reset. Use a single D pin as the reference load.
    _, _, ready, low, _, _ = generic_schedule.relay_timing(generic_schedule.CAP_FF[0])
    allowance = ceil(ready + low)
    bases = [tightest(extra) for extra in (0, allowance, allowance + step)]
    for slack in range(0, max(1, critical - bases[0][0]), step):
        for base in bases:
            budgets = tuple(cap + slack for cap in base)
            if not slack or budgets[0] < critical:
                yield budgets


def cuts(graph, gates, inputs, outputs, banks, *, liberty, limit=8):
    """Yield distinct (label, bit-to-bank assignment) pairs, tightest split first.

    Charge one relay per live net at each bank. Relax the path budget in
    gate-delay steps to find cheaper cuts and penalize short paths to give
    the balancer alternatives. The compiler times each emitted candidate
    with its actual relay loads and pulse trees.
    """
    if banks < 1 or limit < 1:
        raise ValueError("expected positive bank and cut counts")
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError("expected combinational logic")
    if banks == 1:
        yield "single", dict.fromkeys(sorted(graph), 0)
        return
    if len(gates) < banks:
        return

    # Unused input bits have no capture pin and incur no relay cost.
    active = graph.subgraph(n for n in graph if graph.out_degree(n) or n in outputs)
    windows, gate_paths = path_windows(active, gates, [n for n in inputs if n in active], outputs, liberty)
    seen = set()
    for budgets in _budgets(active, gate_paths, banks):
        for label, weight in (("area", 0), ("spread", 100 / max(budgets))):
            assignment = cut_search.cut(active, windows, budgets,
                                        early_ps=budgets, weight=weight, gate_paths=gate_paths)
            if len({assignment[n] for n in gates}) < banks:
                continue
            key = tuple(assignment[n] for n in sorted(gates))
            if key in seen:
                continue
            seen.add(key)
            tag = "_".join(map(str, budgets))
            yield f"{label}_{tag}ps", {n: assignment.get(n, 0) for n in sorted(graph)}
            if len(seen) == limit:
                return
