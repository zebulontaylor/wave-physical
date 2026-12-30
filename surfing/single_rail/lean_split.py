"""Stagger E on the recoded two-bank carry cut.

Run from wave-physical with a compact cut from lean_cut.

python3 -B -m surfing.single_rail.lean_carry cut2 carry4 --generate --carry-or
python3 -B -m surfing.single_rail.lean_split carry4 split

Route the split mapping before fitting its pulse schedule.
"""

import argparse
import json
from pathlib import Path
import shutil

from surfing.single_rail import balance, lean_leaf, lean_pad, map as mapper, retime, route


EARLY = (34, 35, 37, 169, 171, 265, 267)
OTHER = (36, 172, 237, 259, 260, 268, 272)
LATE = 236
OUTPUT_LATE = (42, 43)


def stagger(design):
    """Feed two groups directly from eval0 and delay the late carry by one buffer."""
    data, (first, output) = lean_leaf._groups(design)
    if first.keys() != {*EARLY, *OTHER, LATE} or output.keys() != set(range(34, 44)):
        raise ValueError("expected the 15 internal and ten output relays of the recoded carry")

    clocks = []

    def buffer(name, bank, source, net):
        clocks.append(dict(name=name, stage=bank, type=mapper.BUFFER, pins=dict(A=source, X=net)))
        return net

    e0, e1 = design["evaluates"]
    f0, f1 = design["phases"]
    # The two direct branches limit E loading. The later data at l0_236
    # needs the second buffer on the first branch.
    early = buffer("eclk0", 0, e0, "eroot0")
    other = buffer("ebuf0_0", 0, e0, "eleaf0_0")
    late = buffer("ebuf0_1", 0, early, "eleaf0_1")
    fast_a = buffer("clk0", 0, f0, "root0")
    fast_b = buffer("buf0_1", 0, f0, "leaf0_1")
    output_e = buffer("eclk1", 1, e1, "eroot1")
    output_late = buffer("ebuf1_1", 1, output_e, "eleaf1_1")
    output_fast = buffer("clk1", 1, f1, "root1")
    for number in EARLY:
        first[number]["pins"].update(E=early, FAST=fast_a)
    for number in OTHER:
        first[number]["pins"].update(E=other, FAST=fast_b)
    first[LATE]["pins"].update(E=late, FAST=fast_a)
    for number, relay in output.items():
        relay["pins"].update(E=output_late if number in OUTPUT_LATE else output_e, FAST=output_fast)
    design["cells"] = clocks + data


def build(source, out, liberty):
    """Check the carry mapping, rebalance D, and prove the resulting arithmetic."""
    design = json.loads((source / "design.json").read_text())
    report = json.loads((source / "balance.json").read_text())
    hashes = {p.name: retime.digest(p) for p in (mapper.RTL, liberty, source / "mapped.v")}
    controls = design["phases"] + design.get("evaluates", [])
    mapped = mapper.verilog("dot4_sr", design["inputs"] + controls, design["outputs"], design["cells"])
    if ("evaluates" not in design or liberty.name != mapper.TT or design["sha256"] != hashes
            or report["mapped_sha256"] != hashes["mapped.v"]
            or mapped != (source / "mapped.v").read_text()
            or report.get("generate") != 237 or report.get("carry_or") != 239):
        raise ValueError("expected the recoded carry mapping and its original TT library and RTL")

    edits = lean_pad.revise(design, report, remove=[], add=["l0_171/D"],
                            compress=["l0_265/D", "l0_34/D"], swaps=[])
    stagger(design)
    out.mkdir(parents=True)
    for name in ("source.v", "small.lib"):
        shutil.copyfile(source / name, out / name)
    mapper.emit(out, design)
    report.update(base_sha256=retime.digest(out / "mapped.v"), source_sha256=hashes["mapped.v"],
                  edits=edits, clock_rewire=dict(early_e=EARLY, late0=[LATE], late1=OUTPUT_LATE))
    before = retime.timing(design, report, liberty)
    balance.insert(design, edits)
    after = retime.timing(design, report, liberty)
    report["stages"] = [dict(stage=i, before=a, after=b, target_ps=b["spread_ps"])
                        for i, (a, b) in enumerate(zip(before, after, strict=True))]
    report["delay_area_um2"] = balance.delay_area(report)
    mapper.emit(out, design)
    mapper.prove(out, design, liberty)
    hashes["mapped.v"] = retime.digest(out / "mapped.v")
    design["sha256"] = hashes
    report["mapped_sha256"] = hashes["mapped.v"]
    route.write_json(out / "design.json", design)
    route.write_json(out / "balance.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--liberty", type=Path, default=route.OPENROAD / "test/sky130hd" / mapper.TT)
    print(json.dumps(build(**vars(parser.parse_args())), indent=2))


if __name__ == "__main__":
    main()
