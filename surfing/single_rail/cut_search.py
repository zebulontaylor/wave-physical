"""Choose FAST banks with separate path budgets in ps.

From wave-physical, run with SKY130HD set and a fresh output directory.

python3 -B -m surfing.single_rail.cut_search /tmp/dot --budget-ps 1700 1050 900

Use --compact to search the explicit HD adders. The budgets constrain the
original mapped paths. Each emitted variant gets a fresh area and period
estimate with the relay loads and clock trees in place.
"""

import argparse
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import shutil

import networkx as nx

from . import balance, map as mapper, screen


def path_windows(netlist, liberty, *, arc_extrema=False):
    """Propagate delays from each possible cut net through the mapped logic."""
    graph, gates, inputs, _ = netlist
    design = mapper.assemble(*netlist, 1, None, pulse=True)
    timing = balance.graph(design, 0, liberty, 1.8)
    pins = dict(zip(inputs, mapper.INPUTS))
    pins.update({n: f"g{n}/{mapper.output_pin(kind)}" for n, (kind, _) in gates.items()})
    return propagate(graph, pins, timing, arc_extrema=arc_extrema)


def propagate(graph, pins, timing, *, arc_extrema=False):
    """Return the earliest and latest delay in ps for each reachable pair of nets."""
    paths = {}
    windows = {}
    for net in nx.topological_sort(graph):
        merged = {}
        for edge in balance.EDGES:
            pin = pins[net], edge
            paths[pin] = {net: (0, 0)}
            for arc in timing.inputs.get(pin, ()):
                for source, (early, late) in paths[arc.source].items():
                    lo, hi = paths[pin].get(source, (float("inf"), 0))
                    paths[pin][source] = min(lo, early + arc.early), max(hi, late + arc.late)
            for source, (early, late) in paths[pin].items():
                lo, hi = merged.get(source, (float("inf"), 0))
                merged[source] = min(lo, early), max(hi, late)
        for source, bounds in merged.items():
            windows[source, net] = bounds
        if arc_extrema:
            # Let either polarity feed the next gate to sum the individual
            # worst arc delays, even when transitions would not match.
            for edge in balance.EDGES:
                paths[pins[net], edge] = merged
    return windows


def bank_windows(graph, windows, assignment, stages):
    """Read each relay's D window from the preceding bank's live nets.

    A bypass has a zero-length path. A shared net contributes one window
    per boundary, even if several gates consume it in the following bank.
    """
    if (set(assignment) != set(graph) or any(i not in range(stages) for i in assignment.values())
            or any(assignment[n] for n in graph if not graph.in_degree(n))
            or any(assignment[a] > assignment[b] for a, b in graph.edges)):
        raise ValueError("invalid bank assignment")
    last_use = {n: max((assignment[c] for c in graph.successors(n)), default=stages)
                for n in graph}
    launches = [n for n in graph if not graph.in_degree(n)]
    banks = []
    for i in range(stages):
        relays = {}
        for net in graph:
            if assignment[net] <= i < last_use[net]:
                paths = [windows[s, net] for s in launches if (s, net) in windows]
                relays[net] = min(lo for lo, _ in paths), max(hi for _, hi in paths)
        banks.append(relays)
        launches = relays
    return banks


def retimings(graph, assignment, stages):
    """Advance or defer one gate while keeping every dependency ordered."""
    for net in sorted(graph):
        if not graph.in_degree(net):
            continue
        bank = assignment[net]
        if bank and all(assignment[p] < bank for p in graph.predecessors(net)):
            yield {**assignment, net: bank - 1}
        if bank < stages - 1 and all(assignment[c] > bank for c in graph.successors(net)):
            yield {**assignment, net: bank + 1}


def cut(graph, windows, budgets, *, early_ps=450, weight=0, gate_paths=None):
    """Charge each live net once per boundary, with a premium for short paths.

    With gate_paths, constrain the delay from the first gate's input to
    the last gate's output. This distinguishes a path already cut before
    its last gate from an unrelated bypass on the same launch net.
    """
    targets = [early_ps] * len(budgets) if isinstance(early_ps, (int, float)) else list(early_ps)
    if (len(budgets) < 2 or min(budgets) <= 0 or len(targets) != len(budgets)
            or min(*targets, weight) < 0):
        raise ValueError("expected at least two positive budgets and nonnegative penalties")
    order = list(nx.lexicographical_topological_sort(graph))
    inputs = [n for n in order if not graph.in_degree(n)]
    outputs = [n for n in order if not graph.out_degree(n)]
    last = len(budgets) - 2
    flow = nx.DiGraph()
    hard = 1 + len(order) * (100 * (last + 1) + sum(ceil(weight * t) for t in targets))

    def require(left, right):
        flow.add_edge(left, right, capacity=hard)

    for net in order:
        if gate_paths is None or weight:
            prefix = [windows[n, net] for n in inputs if (n, net) in windows]
            suffix = [windows[net, n] for n in outputs if (net, n) in windows]
        for i in range(last + 1):
            here = net, i
            live = net, i, "live"
            if i:
                require(here, (net, i - 1))
            if net in inputs:
                require(here, "last")
            if net in outputs:
                require("first", live)
            for consumer in graph.successors(net):
                require(here, (consumer, i))
                require((consumer, i), live)

            # A live wire crosses this boundary if a consumer is later
            # (or the wire is an output) and the driver is already present.
            penalty = 0
            if i == 0:
                if gate_paths is None and max(hi for _, hi in prefix) > budgets[0]:
                    require("first", here)
                if weight:
                    penalty += max(0, targets[0] - min(lo for lo, _ in prefix))
            if i == last:
                if gate_paths is None and max(hi for _, hi in suffix) > budgets[-1]:
                    require(live, "last")
                if weight:
                    penalty += max(0, targets[-1] - min(lo for lo, _ in suffix))
            flow.add_edge(live, here, capacity=100 + round(weight * penalty))
            if i:
                # A net that is live across both cuts bypasses the middle
                # bank. Its D arrival is zero regardless of its prefix delay.
                flow.add_edge(live, (net, i - 1), capacity=round(weight * targets[i]))

    if gate_paths is None:
        for i in range(1, last + 1):
            # A path too long for bank i that starts at a live net from
            # bank i-1 must cross another boundary before its destination.
            for (source, net), (_, late) in windows.items():
                if late > budgets[i]:
                    require((source, i - 1, "live"), (net, i))
    else:
        for i, budget in enumerate(budgets):
            for (head, tail), delay in gate_paths.items():
                if delay <= budget:
                    continue
                # A shorter over-budget subpath already forces this path
                # across a boundary. Keep only its first overlong endpoint.
                if any(gate_paths.get((head, p), 0) > budget for p in graph.predecessors(tail)):
                    continue
                # The first gate must precede bank i or the last gate
                # must follow it. Monotonicity covers the gates between.
                left = (head, i - 1) if i else "first"
                right = (tail, i) if i <= last else "last"
                require(left, right)

    cost, (later, _) = nx.minimum_cut(flow, "first", "last")
    if cost >= hard:
        raise ValueError("no cut meets the path budgets")
    return {n: sum((n, i) in later for i in range(last + 1)) for n in order}


def search(root, liberty, budgets, weights, early_ps, first_spread, spread, allowance, *,
           arc_extrema=False, compact=False):
    root.mkdir(parents=True, exist_ok=False)
    if compact:
        from . import compact as compact_mapper
        netlist = compact_mapper.synthesize(root, liberty)
    else:
        netlist = mapper.synthesize(root, liberty)
    windows = path_windows(netlist, liberty, arc_extrema=arc_extrema)
    graph = netlist[0]
    area = screen.relay_area(screen.LEF)
    report = dict(variants=[], rejected=[], early_ps=early_ps, first_spread_ps=first_spread,
                  arc_extrema=arc_extrema, compact=compact,
                  spread_ps=spread, allowance_ps=allowance, relay_um2=area)
    seen = set()
    for budget in budgets:
        for weight in weights:
            name = "b" + "-".join(map(str, budget)) + f"w{weight:g}"
            base = root / name
            try:
                assignment = cut(graph, windows, budget, early_ps=early_ps, weight=weight)
                key = len(budget), tuple(assignment.values())
                if key in seen:
                    continue
                seen.add(key)
                design = mapper.assemble(*netlist, len(budget), None, pulse=True, assignment=assignment)
            except ValueError as err:
                report["rejected"].append(dict(variant=name, reason=str(err)))
                continue
            base.mkdir()
            for filename in ("source.v", "small.lib"):
                shutil.copyfile(root / filename, base / filename)
            mapper.emit(base, design)
            mapper.prove(base, design)
            design["sha256"] = {p.name: sha256(p.read_bytes()).hexdigest()
                                for p in (mapper.RTL, liberty, base / "mapped.v")}
            (base / "design.json").write_text(json.dumps(design, indent=2) + "\n")
            params = dict(budget_ps=budget, weight=weight)
            report["variants"].append(dict(screen.measure(base, liberty, area), **params))
            if spread is None and first_spread is None:
                continue
            out = root / (name + "padded")
            try:
                plan = balance.balance(base, out, liberty, spread, allowance, first_spread=first_spread)
            except ValueError as err:
                report["rejected"].append(dict(variant=out.name, reason=str(err)))
                continue
            if plan["edits"]:
                report["variants"].append(dict(screen.measure(out, liberty, area), **params))
    screen.rank(report, screen.WEAK_UTIL)
    (root / "screen.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    parser.add_argument("--budget-ps", type=int, nargs="+", action="append", required=True,
                        help="two or three stage delay limits, repeat for another cut")
    parser.add_argument("--weight", type=float, nargs="+", default=[0, 1],
                        help="extra cost per 100 ps of early deficit, in relays")
    parser.add_argument("--early-ps", type=int, nargs="+", default=[450],
                        help="one early target or one per bank")
    parser.add_argument("--arc-extrema", action="store_true",
                        help="sum worst gate delays without requiring matching transition polarities")
    parser.add_argument("--compact", action="store_true", help="use the explicit compact HD adders")
    parser.add_argument("--first-spread-ps", type=int)
    parser.add_argument("--spread-ps", type=int)
    parser.add_argument("--allowance-ps", type=int, default=100)
    args = parser.parse_args()
    if any(len(b) not in (2, 3) or min(b) <= 0 for b in args.budget_ps):
        parser.error("each budget needs two or three positive stage limits")
    if len(args.early_ps) > 1 and any(len(b) != len(args.early_ps) for b in args.budget_ps):
        parser.error("each budget needs one early target per bank")
    if min(*args.weight, *args.early_ps, args.allowance_ps) < 0:
        parser.error("weight, early arrival and allowance must be nonnegative")
    if any(s is not None and s <= 0 for s in (args.first_spread_ps, args.spread_ps)):
        parser.error("spread limits must be positive")
    early_ps = args.early_ps[0] if len(args.early_ps) == 1 else args.early_ps
    report = search(args.out, args.liberty, args.budget_ps, args.weight, early_ps,
                    args.first_spread_ps, args.spread_ps, args.allowance_ps,
                    arc_extrema=args.arc_extrema, compact=args.compact)
    for row in report["variants"]:
        print(f"{row['variant']} {row['min_period_ps']} ps  {row['area_period_um2_us']:.3f} µm²·µs")
    for row in report["rejected"]:
        print(f"{row['variant']} {row['reason']}")


if __name__ == "__main__":
    main()
