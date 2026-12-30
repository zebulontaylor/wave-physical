"""Move gates across a two-bank compact cut and adjust its branch delays."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import networkx as nx

from . import balance, compact, map as mapper, retime, route


def exchange_terms(graph, gates, left, right):
    """Swap two equal-weight terms between adjacent adders before placing the cut."""
    if left == right or left not in gates or right not in gates or not all(
            graph.out_degree(n) for n in (left, right)):
        raise ValueError("expected two distinct internal gate outputs")
    exchange = {left: right, right: left}
    for consumer in set(graph.successors(left)) | set(graph.successors(right)):
        pins = gates[consumer][1]
        for pin, net in pins.items():
            if net in exchange:
                pins[pin] = exchange[net]
    graph.remove_edges_from([*graph.out_edges(left), *graph.out_edges(right)])
    for consumer, (_, pins) in gates.items():
        for net in (left, right):
            if net in pins.values():
                graph.add_edge(net, consumer)
    if not nx.is_directed_acyclic_graph(graph):
        raise ValueError("exchange creates a combinational loop")


def swap_inputs(gates, swaps):
    """Exchange only equivalent pins on commutative gates or within an AOI/OAI pair."""
    for spec in swaps:
        gate, left, right = spec.split("/")
        kind, pins = gates[int(gate.removeprefix("g"))]
        pairs = ({"A1", "A2"}, {"B1", "B2"}) if kind in ("a22oi_1", "o22ai_1") else ({"A", "B"},)
        if {left, right} not in pairs or left not in pins or right not in pins:
            raise ValueError(f"asymmetric inputs {spec}")
        pins[left], pins[right] = pins[right], pins[left]


def build(source, out, liberty, *, advance=(), retreat=(), swap=(), exchange=(), add=(), remove=(),
          rewrite=None):
    """Recreate the source, apply the cut and prove the emitted arithmetic.

    Each add or remove changes the chain length by one. A removed relay's
    delay must be removed explicitly so a cut cannot drop padding silently.
    An optional rewrite edits the graph and gates in place before assembly.
    Return its parameters for the balance report. ABC checks every rewrite.
    """
    if out.exists():
        raise FileExistsError(out)
    original = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    if len(original["banks"]) != 2 or "evaluates" not in original:
        raise ValueError("expected a two-bank pulse mapping")
    hashes = {path.name: retime.digest(path) for path in (mapper.RTL, liberty, source / "mapped.v")}
    if (liberty.name != mapper.TT or original["sha256"] != hashes
            or report["mapped_sha256"] != hashes["mapped.v"]):
        raise ValueError("mapping or library hash mismatch")

    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        mapping = compact.synthesize(work, liberty)
        graph, gates, inputs, _ = mapping
        assignment = dict.fromkeys(inputs, 0)
        assignment.update({int(c["name"][1:]): c["stage"] for c in original["cells"]
                           if c["name"].startswith("g") and c["type"] not in mapper.DELAYS})
        base = mapper.assemble(*mapping, 2, original["depth_limit"], pulse=True, assignment=assignment)
        mapper.emit(work, base)
        if retime.digest(work / "mapped.v") != report["base_sha256"]:
            raise ValueError("base netlist hash mismatch")
        balance.insert(base, report["edits"])
        base["sha256"] = hashes
        mapper.emit(work, base)
        if base != original or retime.digest(work / "mapped.v") != hashes["mapped.v"]:
            raise ValueError("source differs from compact logic and delay edits")
        for stage, moves in enumerate((advance, retreat)):
            for net in moves:
                if net not in gates or assignment[net] == stage:
                    raise ValueError(f"invalid move for g{net}")
                assignment[net] = stage
        swap_inputs(gates, swap)
        if exchange:
            exchange_terms(graph, gates, *exchange)
        if rewrite is not None:
            params = rewrite(graph, gates, inputs)
        design = mapper.assemble(*mapping, 2, None, pulse=True, assignment=assignment)
        mapper.emit(work, design)
        base_hash = retime.digest(work / "mapped.v")

        counts = Counter()
        for edit in report["edits"]:
            counts[edit["sink"]] += edit["count"]
        counts.update(add)
        counts.subtract(remove)
        if min(counts.values(), default=0) < 0:
            raise ValueError("cannot remove a missing delay")
        edits = [dict(sink=sink, count=count, cell=mapper.PREFIX + report["cell"])
                 for sink, count in counts.items() if count]
        retime.check_sinks(design, (edit["sink"] for edit in edits))
        before = retime.timing(design, report, liberty)
        balance.insert(design, edits)
        after = retime.timing(design, report, liberty)
        mapper.emit(work, design)
        mapper.prove(work, design, liberty)
        hashes["mapped.v"] = retime.digest(work / "mapped.v")
        design["sha256"] = hashes
        # Recompute the achieved spreads. The routed traces set the period.
        stages = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
                  for i, (a, b) in enumerate(zip(before, after, strict=True))]
        updated = dict(base_sha256=base_hash, mapped_sha256=hashes["mapped.v"], edits=edits,
                       stages=stages, load_ff=report["load_ff"], cell=report["cell"],
                       allowance_ps=report["allowance_ps"], skip_first=False,
                       source_sha256=report["mapped_sha256"], advance=advance, retreat=retreat,
                       swap=swap, exchange=exchange, add=add, remove=remove)
        updated["delay_area_um2"] = balance.delay_area(updated)
        if rewrite is not None:
            updated["rewrite"] = params
        route.write_json(work / "design.json", design)
        route.write_json(work / "balance.json", updated)
        shutil.copytree(work, out, ignore=shutil.ignore_patterns("logic.json", "synth.*"))
        return updated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path,
                        default=Path(os.environ.get("SKY130HD", route.OPENROAD / "test/sky130hd")) / mapper.TT)
    parser.add_argument("--advance", type=int, nargs="+", default=[], help="gate numbers to move to bank 0")
    parser.add_argument("--retreat", type=int, nargs="+", default=[], help="gate numbers to move to bank 1")
    parser.add_argument("--swap", nargs="+", default=[], help="symmetric inputs such as g239/B1/B2")
    parser.add_argument("--exchange", type=int, nargs=2, default=[], help="equal-weight terms to exchange")
    parser.add_argument("--add", nargs="+", default=[], help="delay sinks such as l0_173/D")
    parser.add_argument("--remove", nargs="+", default=[], help="delay sinks to shorten by one cell")
    args = parser.parse_args()
    print(json.dumps(build(**vars(args)), indent=2))


if __name__ == "__main__":
    main()
