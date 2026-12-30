"""Search two FAST banks on compact dot4 logic or a proved pulse mapping.

From wave-physical with SKY130HD set, run

python3 -B -m surfing.single_rail.boundary_search build/cuts --source build/p24

The budgets apply to the unpadded data paths. Each candidate gets new
clock groups, delay edits, a TT schedule estimate and arithmetic proofs.
"""

import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import networkx as nx

from . import balance, compact, cut_search, lean_leaf, map as mapper, moves, optimize, retime, screen, sizes


DEFAULT_BUDGETS = ((1700, 1050), (1700, 1100), (1750, 1100), (1800, 1050),
                   (1850, 1050), (1900, 900))


def read_source(source, liberty):
    """Collapse relay aliases and branch delays without resynthesizing the gates."""
    design, report = moves._load(source, liberty)
    optimize._validate_controls(design)
    moves._unpad(design, report)
    data, relays = lean_leaf._groups(design)
    if [len(r) for r in relays] != [b["relays"] for b in design["banks"]]:
        raise ValueError("relay count mismatch")

    # Keep primary input IDs separate from gates. An input bypass can
    # become a relay instance name, so its ID must also be a valid suffix.
    first = 1 + max(int(c["name"][1:]) for c in data if c["type"] != mapper.RELAY)
    inputs = list(range(first, first + len(mapper.INPUTS)))
    wires = dict(zip(mapper.INPUTS, inputs))
    graph = nx.DiGraph()
    graph.add_nodes_from(inputs)
    gates = {}
    assignment = dict.fromkeys(inputs, 0)
    for cell in data:
        kind, pins = cell["type"], cell["pins"]
        if kind == mapper.RELAY:
            wires[pins["X"]] = wires[pins["D"]]
            continue
        net = int(cell["name"].removeprefix("g"))
        if net in assignment or kind not in mapper.DATA_LOGIC:
            raise ValueError(f"unexpected gate {cell['name']}")
        output = mapper.output_pin(kind)
        gates[net] = kind, {pin: wires[name] for pin, name in pins.items() if pin != output}
        graph.add_edges_from((src, net) for src in gates[net][1].values())
        wires[pins[output]] = net
        assignment[net] = cell["stage"]
    outputs = [wires[name] for name in mapper.OUTPUTS]
    if set(outputs) != {n for n in graph if not graph.out_degree(n)}:
        raise ValueError("unexpected output nets")
    netlist = graph, gates, inputs, outputs
    mapper.assemble(*netlist, 2, None, pulse=True, assignment=assignment)
    return netlist, assignment, design["sha256"]["mapped.v"]


def candidates(graph, windows, budgets, early_ps, original=None):
    """Rank distinct cuts by delay spread, padding demand and relay count."""
    order = sorted(graph)
    seen = {tuple(original[n] for n in order)} if original is not None else set()
    ranked = []
    rejected = []
    for budget in budgets:
        seeds = []
        for weight in (0, 0.1, 1):
            try:
                seeds.append(cut_search.cut(graph, windows, budget, early_ps=early_ps, weight=weight))
            except ValueError as err:
                rejected.append(dict(budget_ps=budget, reason=str(err)))
                break
        if original is not None:
            seeds.append(original)
        for seed in seeds:
            for assignment in (seed, *cut_search.retimings(graph, seed, 2)):
                key = tuple(assignment[n] for n in order)
                if key in seen:
                    continue
                banks = cut_search.bank_windows(graph, windows, assignment, 2)
                late = [max(hi for _, hi in bank.values()) for bank in banks]
                if any(t > bound for t, bound in zip(late, budget)):
                    continue
                seen.add(key)
                deficits = [sum(max(0, target - lo) for lo, _ in bank.values())
                            for bank, target in zip(banks, early_ps)]
                # Reserve the preceding bank's FAST recovery and X travel
                # for the second bank. The paired scheduler checks each leaf.
                spread = max(late[0] - early_ps[0], late[1] - early_ps[1] + 650)
                score = (spread, sum(deficits), len(banks[0]), key)
                ranked.append((score, assignment, budget))
    ranked.sort(key=lambda item: item[0])
    return ranked, rejected


def regroup(design, timing):
    """Put late D pins on the delayed E branch and split FAST fanout."""
    groups = []
    for graph in timing:
        arrivals = graph.arrivals([])
        groups.append(sorted((max(arrivals[pin, edge][1] for edge in balance.EDGES),
                              int(pin.split("_")[1].split("/")[0]))
                             for pin, edge in graph.endpoints if edge == "rise"))
    first, last = groups
    if len(first) <= 1 or len(first) > 16:
        return
    half = (len(first) + 1) // 2
    fast = [n for _, n in first[:half]]
    # A second E buffer on the first bank adds that delay to every
    # downstream path using its relays. Split large banks in parallel.
    third = len(first) // 3
    early = [n for _, n in first[:third]] if len(first) > 8 else fast
    parallel = [n for _, n in first[third:2 * third]] if len(first) > 8 else []
    late = [n for delay, n in last if delay >= last[-1][0] - 130]
    lean_leaf.regroup(design, early_e=early, fast_a=fast, parallel_e=parallel,
                      late1=late if len(late) < len(last) else [])


def build(folder, netlist, assignment, liberty, budget, early_ps, source_hash):
    """Reload both banks and solve for branch delays on their current pins."""
    design = mapper.assemble(*netlist, 2, None, pulse=True, assignment=assignment)
    timing = [balance.graph(design, i, liberty, 1.8) for i in range(2)]
    before = [balance.bounds(g) for g in timing]
    if any(row["late_ps"] > limit for row, limit in zip(before, budget)):
        raise ValueError("loaded bank exceeds its path budget")
    regroup(design, timing)
    mapper.emit(folder, design)
    base_hash = retime.digest(folder / "mapped.v")
    edits = []
    cell = "clkdlybuf4s25_1"
    for g, row, target in zip(timing, before, early_ps):
        if row["early_ps"] < target:
            spread = row["late_ps"] + 50 - target
            edits.extend(balance.plan(g, spread, 50, 5, cell))
    for edit in edits:
        if edit["count"] == 2:
            edit.update(cell=mapper.PREFIX + "dlygate4sd3_1", count=1)
    balance.insert(design, edits)
    report = dict(base_sha256=base_hash, edits=edits, load_ff=1.8, cell=cell,
                  allowance_ps=100, skip_first=False, source_sha256=source_hash)
    after = retime.timing(design, report, liberty)
    if any(b["late_ps"] > a["late_ps"] + report["allowance_ps"] for a, b in zip(before, after)):
        raise ValueError("reloaded delay cells exceed the late allowance")
    report["stages"] = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"],
                             early_deficit_ps=max(0, target - b["early_ps"]))
                        for i, (a, b, target) in enumerate(zip(before, after, early_ps))]
    report["delay_area_um2"] = balance.delay_area(report)
    mapper.emit(folder, design)
    design["sha256"] = {p.name: retime.digest(p) for p in (mapper.RTL, liberty, folder / "mapped.v")}
    report["mapped_sha256"] = design["sha256"]["mapped.v"]
    for name, obj in (("design", design), ("balance", report)):
        (folder / f"{name}.json").write_text(json.dumps(obj, indent=2) + "\n")
    summary = optimize.score(folder, liberty)
    return dict(summary, budget_ps=budget, stages=report["stages"])


def generate(root, liberty, limit=3, *, source=None, budgets=None, area_um2=2321, early_ps=(600, 190)):
    """Prove up to limit cuts in a fresh directory and return their static screen."""
    root, liberty = Path(root), Path(liberty).resolve()
    budgets = DEFAULT_BUDGETS if budgets is None else budgets
    if (liberty.name != mapper.TT or limit <= 0 or area_um2 <= 0 or not budgets
            or any(len(b) != 2 or min(b) <= 0 for b in budgets)
            or len(early_ps) != 2 or min(early_ps) < 0):
        raise ValueError("expected TT, positive limits and two budgets and early targets per cut")
    root.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        if source is None:
            netlist = compact.synthesize(work, liberty)
            original = source_hash = None
        else:
            source = Path(source)
            netlist, original, source_hash = read_source(source, liberty)
            shutil.copyfile(source / "source.v", work / "source.v")
            sizes.write_library(work, liberty)
        windows = cut_search.path_windows(netlist, liberty)
        ranked, rejected = candidates(netlist[0], windows, budgets, early_ps, original)
        report = dict(variants=[], rejected=rejected, source_sha256=source_hash,
                      early_ps=early_ps, area_limit_um2=area_um2, budgets_ps=budgets)
        screened = []
        for i, (_, assignment, budget) in enumerate(ranked):
            if len(screened) >= 2 * limit:
                break
            folder = work / f"cut{i:03}"
            folder.mkdir()
            for name in ("source.v", "small.lib"):
                shutil.copyfile(work / name, folder / name)
            try:
                row = build(folder, netlist, assignment, liberty, budget, early_ps, source_hash)
            except ValueError as err:
                rejected.append(dict(variant=folder.name, reason=str(err)))
                continue
            if row["area_um2"] > area_um2:
                rejected.append(dict(variant=folder.name, reason="area limit", area_um2=row["area_um2"]))
                continue
            screened.append(row)
        screened.sort(key=lambda row: (row["min_period_ps"], row["area_um2"], row["variant"]))
        for row in screened[:limit]:
            folder = work / row["variant"]
            design = json.loads((folder / "design.json").read_text())
            mapper.prove(folder, design, liberty)
            folder.rename(root / folder.name)
            report["variants"].append(row)
    screen.rank(report, screen.WEAK_UTIL)
    (root / "screen.json").write_text(json.dumps(report, indent=2) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--source", type=Path, help="proved two-bank mapping to recut")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    parser.add_argument("--budget-ps", dest="budgets", nargs=2, type=int, action="append")
    parser.add_argument("--early-ps", nargs=2, type=int, default=(600, 190))
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--area-um2", type=float, default=2321)
    report = generate(**vars(parser.parse_args()))
    for row in report["variants"]:
        print(row["variant"], row["min_period_ps"], "ps", row["area_um2"], "µm²")
    if not report["variants"]:
        raise SystemExit("no cut passed the screen")


if __name__ == "__main__":
    main()
