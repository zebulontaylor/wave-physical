"""Reassociate weighted dot compressors and choose their input pins.

Pass a balanced compact two-bank mapping with depth 9 and write the proved
candidate to a fresh directory. Route it before fitting the pulse schedule.
"""

import argparse
import json
import os
from pathlib import Path
import shutil

import networkx as nx

from . import balance, compact, evidence, lean_pad, map as mapper, retime
from .route import write_json
from ..wires.report import digest


def regroup(gates, triples):
    """Redistribute equal-weight inputs across a group of full adders.

    A sum net identifies its final XOR. The other XOR feeds the sum and the
    carry. Keep each adder's two outputs, and connect the late bit directly
    to the final XOR and carry.
    """
    old = []
    new = []
    changes = []
    for total, carry, a, b, c in triples:
        kind, parity = gates[total]
        pair = parity["A"]
        pair_kind, first = gates[pair]
        carry_kind, high = gates[carry]
        if (kind != "xor2_1" or pair_kind != kind or carry_kind != "a22oi_1"
                or high != dict(A1=first["A"], A2=first["B"], B1=pair, B2=parity["B"])):
            raise ValueError(f"unexpected full adder at g{total}")
        old.extend((first["A"], first["B"], parity["B"]))
        new.extend((a, b, c))
        changes.append((first, parity, high, a, b, c))
    if sorted(old) != sorted(new):
        raise ValueError("regrouping changed the compressor inputs")
    for first, parity, high, a, b, c in changes:
        first.update(A=a, B=b)
        parity.update(B=c)
        high.update(A1=a, A2=b, B2=c)


def split_carries(gates, assignment):
    """Use a separate generate term on the two slow active-low carries.

    O22AI computes ~((a | b) & (p | c)). When a | b is true, a & b
    equals a XNOR b. Otherwise p is irrelevant. The sum still needs the
    XNOR, but the carry can use the faster AND and reduce the XOR load.
    """
    for carry in (174, 262):
        kind, pins = gates[carry]
        a, b = pins["A1"], pins["A2"]
        pair_kind, pair = gates[pins["B1"]]
        if (kind != "o22ai_1" or pair_kind != "xnor2_1"
                or {a, b} != {pair["A"], pair["B"]}):
            raise ValueError(f"unexpected carry gate g{carry}")
        generate = max(gates) + 1
        gates[generate] = "and2_1", dict(A=a, B=b)
        assignment[generate] = assignment[carry]
        pins["B1"] = generate


def rewire(gates, profile="a"):
    if profile == "b":
        # Both inputs of the first pair arrive before sum 227, which can
        # feed both outputs directly. The second pair takes carries 193
        # and 196 while the 203 path is still settling.
        regroup(gates, [
            (230, 231, 199, 224, 227),
            (233, 234, 196, 193, 203),
            (236, 237, 230, 201, 233),
        ])
        for net in (37, 123, 124, 127, 176, 229, 230, 236):
            pins = gates[net][1]
            pins["A"], pins["B"] = pins["B"], pins["A"]
        for net in (196, 237, 239, 270):
            pins = gates[net][1]
            pins["B1"], pins["B2"] = pins["B2"], pins["B1"]
        pins = gates[237][1]
        pins["A1"], pins["A2"] = pins["A2"], pins["A1"]
        return
    if profile != "a":
        raise ValueError("unknown compressor profile")
    # Reduce 199 and 193 first, then take 196 as the third input.
    # Carry 203 feeds the other adder directly.
    regroup(gates, [
        (230, 231, 199, 193, 196),
        (233, 234, 224, 227, 203),
        (236, 237, 230, 201, 233),
    ])
    # Try alternate pin orders on the two series stacks of each carry gate.
    for kind, pins in gates.values():
        if kind == "a22oi_1":
            pins["B1"], pins["B2"] = pins["B2"], pins["B1"]
        elif kind == "o22ai_1":
            pins["A1"], pins["A2"] = pins["A2"], pins["A1"]
    for net in (37, 111, 123, 124, 168, 169, 194, 229, 230, 235, 236, 267):
        pins = gates[net][1]
        pins["A"], pins["B"] = pins["B"], pins["A"]


def read_base(base, out, liberty):
    """Rebuild the cut and its padding before reusing the bank assignment."""
    original = json.loads((base / "design.json").read_text())
    report = json.loads((base / "balance.json").read_text())
    hashes = {path.name: digest(path) for path in (mapper.RTL, liberty, base / "mapped.v")}
    if (original["sha256"] != hashes or report["mapped_sha256"] != hashes["mapped.v"]
            or len(original["banks"]) != 2 or original["depth_limit"] != 9
            or len(report["stages"]) != 2):
        raise ValueError("expected a balanced compact two-bank depth-9 mapping")
    graph, gates, inputs, outputs = compact.synthesize(out, liberty)
    assignment = dict.fromkeys(inputs, 0)
    for cell in original["cells"]:
        if cell["name"].startswith("g") and cell["name"][1:].isdigit():
            assignment[int(cell["name"][1:])] = cell["stage"]
    design = mapper.assemble(graph, gates, inputs, outputs, 2, 9, pulse=True,
                             assignment=assignment)
    mapper.emit(out, design)
    if digest(out / "mapped.v") != report["base_sha256"]:
        raise ValueError("base cut differs from compact synthesis")
    balance.insert(design, report["edits"])
    design["sha256"] = hashes
    mapper.emit(out, design)
    if design != original or digest(out / "mapped.v") != hashes["mapped.v"]:
        raise ValueError("base mapping differs from the recorded delay edits")
    return gates, inputs, outputs, assignment, report


def separate_terms(design):
    """Decouple both carry gates from the XORs that compute sum bits 4 and 5.

    The bit-4 O22AI ignores B1 when A1 and A2 are both low. The bit-5
    A22OI ignores B2 when both are high. On the remaining input pairs,
    AND equals XNOR for bit 4 and OR equals XOR for bit 5.
    """
    cells = {cell["name"]: cell for cell in design["cells"]}
    if (cells["g174"]["type"] != "o22ai_1" or cells["g239"]["type"] != "a22oi_1"
            or cells["g174"]["pins"] != dict(A1="q0_173", A2="q0_125", B1="n172",
                                             B2="q0_169", Y="n174")
            or cells["g239"]["pins"] != dict(A1="q0_233", A2="q0_236", B1="n174",
                                             B2="n238", Y="n239")
            or {"g272", "g273", "g274"} & cells.keys()):
        raise ValueError("expected the combined cut and its bit-4 and bit-5 carry gates")
    before = {
        "g174": [dict(name="g272", stage=1, type="and2_1",
                      pins=dict(A="q0_173", B="q0_125", X="n272"))],
        "g239": [dict(name="g273", stage=1, type="nor2_1",
                      pins=dict(A="q0_233", B="q0_236", Y="n273")),
                 dict(name="g274", stage=1, type="inv_1", pins=dict(A="n273", Y="n274"))],
    }
    cells["g174"]["pins"]["B1"] = "n272"
    cells["g239"]["pins"]["B2"] = "n274"
    design["cells"] = [item for name, cell in cells.items() for item in (*before.get(name, []), cell)]


def build_join(base, out, liberty):
    """Preserve the routed cut and its pulse trees, then prove the new data cones."""
    route, _ = evidence.inventory(base)
    design = json.loads((base / "design.json").read_text())
    report = json.loads((base / "balance.json").read_text())
    if (digest(liberty) != design["sha256"][mapper.TT]
            or digest(mapper.RTL) != design["sha256"][mapper.RTL.name]):
        raise ValueError("expected the original compact RTL and TT library")
    edits = lean_pad.revise(design, report, remove=[], add=[], compress=[], swaps=[])
    separate_terms(design)
    out.mkdir(parents=True, exist_ok=False)
    for name in ("small.lib", "source.v"):
        shutil.copyfile(base / name, out / name)
    mapper.emit(out, design)
    base_hash = digest(out / "mapped.v")
    before = retime.timing(design, report, liberty)
    balance.insert(design, edits)
    after = retime.timing(design, report, liberty)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    design["sha256"]["mapped.v"] = digest(out / "mapped.v")
    stages = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
              for i, (a, b) in enumerate(zip(before, after, strict=True))]
    report.update(source_sha256=route["sha256"]["mapped.v"], base_sha256=base_hash,
                  mapped_sha256=design["sha256"]["mapped.v"], stages=stages,
                  edits=edits, split_carries=[174, 239])
    write_json(out / "design.json", design)
    write_json(out / "balance.json", report)
    return stages


def build(base, out, liberty, profile="a"):
    if profile == "join":
        return build_join(base, out, liberty)
    out.mkdir(parents=True, exist_ok=False)
    gates, inputs, outputs, assignment, report = read_base(base, out, liberty)
    if profile == "c":
        rewire(gates, "a")
        split_carries(gates, assignment)
        # The first carry and fresh bursts had at least 243 ps of extra
        # hold room at this relay, enough to try moving its delay area.
        report["edits"] = [e for e in report["edits"] if e["sink"] != "l0_36/D"]
        report["delay_area_um2"] = balance.delay_area(report)
    else:
        rewire(gates, profile)
    graph = nx.DiGraph()
    graph.add_edges_from((src, net) for net, (_, pins) in gates.items() for src in pins.values())
    design = mapper.assemble(graph, gates, inputs, outputs, 2, 9, pulse=True,
                             assignment=assignment)
    mapper.emit(out, design)
    report["base_sha256"] = digest(out / "mapped.v")
    report.pop("feedback", None)
    for stage in report["stages"]:
        stage["before"] = balance.bounds(balance.graph(design, stage["stage"], liberty, report["load_ff"]))
    balance.insert(design, report["edits"])
    for stage in report["stages"]:
        stage["after"] = balance.bounds(balance.graph(design, stage["stage"], liberty, report["load_ff"]))
        if stage["after"]["spread_ps"] > stage["target_ps"]:
            raise ValueError(f"bank {stage['stage']} exceeds its spread target")
        if stage["after"]["late_ps"] > stage["before"]["late_ps"] + report["allowance_ps"]:
            raise ValueError(f"bank {stage['stage']} exceeds its late allowance")
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    design["sha256"] = {path.name: digest(path) for path in (mapper.RTL, liberty, out / "mapped.v")}
    report["mapped_sha256"] = design["sha256"]["mapped.v"]
    write_json(out / "design.json", design)
    write_json(out / "balance.json", report)
    return report["stages"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--profile", choices=("a", "b", "c", "join"), default="a")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get("SKY130HD", ".")) / mapper.TT)
    args = parser.parse_args()
    print(json.dumps(build(args.base, args.out, args.liberty, args.profile), indent=2))


if __name__ == "__main__":
    main()
