#!/usr/bin/env python3
"""Build matched gate tests from the two existing tile exports."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from gate import launch
from gate.check import read, clock_insertions

BUILD = ROOT / "build/gate"
BOUNDARY = ROOT.parent / "wave-array/elastic/wave_boundary.sv"
TILES = {"elastic_cut": ("compact_cut15", [3200, 2000, 13500]),
         "elastic_r3": ("tile_r3", [3000, 1900, 12400])}
CORNERS = ("tt", "ff", "ss")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def clock_to_q(sdf):
    pattern = (r"\(INSTANCE (\w+)\)\s+\(DELAY\s+\(ABSOLUTE\s+\(IOPATH \(posedge CLK\) Q"
               + launch.TRIPLET * 2)
    return {pin: [int(v.replace(".", "")) for v in (rise, fall)]
            for pin, rise, fall in re.findall(pattern, sdf)}


def corner(folder, tag, period, source):
    inputs, clocks, capture, uncertainty, coverage = launch.load(folder, tag)
    sdf = (folder / f"{tag}.sdf").read_text()
    captures = read(folder / "manifest.json")["captures"]
    outputs = clock_insertions(sdf, captures)
    q = clock_to_q(sdf)
    raw = (folder / tag / "raw.sdf").read_text()
    wires = {name: (int(bit), [int(v.replace(".", "")) for v in (rise, fall or rise)])
             for name, bit, rise, fall in re.findall(
                 r"\(INTERCONNECT (\w+)/Q sums\[(\d+)\]" + launch.TRIPLET + "(?:" + launch.TRIPLET + ")?", raw)}
    if len(wires) != 40 or any(wires[n][0] != i for i, n in enumerate(captures)):
        raise ValueError("Incomplete tile output wires")
    return dict(period_ps=period, source_cq_fs=source, capture_fs=clocks[capture],
                annotation=coverage, uncertainty_ps=uncertainty,
                inputs=[dict(pin=n, edge=e, clk=clocks[n], setup=r["SETUP", e],
                             hold=r["HOLD", e], wire=r["wire", e])
                        for n, r in inputs.items() for e in launch.EDGES],
                outputs=[dict(pin=n, bit=i, clk=outputs[n], cq=q[n], wire=wires[n][1])
                         for i, n in enumerate(captures)])


def prepare(name, tile, periods):
    src, dest = BUILD / tile, BUILD / name
    baseline = BUILD / "compact_cut15"
    ref = read(baseline / "manifest.json")
    manifest = read(src / "manifest.json")
    corners = {}
    for tag, period in zip(CORNERS, periods):
        sdf = baseline / f"{tag}.sdf"
        if digest(sdf) != ref["annotation"][tag]["sdf_sha256"]:
            raise ValueError("Unverified external source")
        source = clock_to_q(sdf.read_text())[ref["launches"][0]]
        corners[tag] = corner(src, tag, period, source)
    dest.mkdir(exist_ok=True)
    names = ["cells.v", "routed.v", "timing.json", *(f"{t}.sdf" for t in CORNERS)]
    for filename in names:
        shutil.copyfile(src / filename, dest / filename)
    shutil.copyfile(BOUNDARY, dest / "wave_boundary.sv")
    cases = [[t, p, 2] for t, p in zip(CORNERS, periods)]
    (dest / "cases.json").write_text(json.dumps(cases, indent=2) + "\n")
    parameters, annotations = [], []
    for index, (tag, data) in enumerate(corners.items()):
        test = ("`ifdef " if index == 0 else "`elsif ") + "CORNER_" + tag.upper()
        rise, fall = data["source_cq_fs"]
        parameters += [test, f"    localparam time Rise = {rise}, Fall = {fall};"]
        annotations += [test, f'        $sdf_annotate("../gate/{name}/{tag}.sdf", dut, , , "MAXIMUM");']
    def bus(pin):
        return "{" + ", ".join(f"dut.{n}.{pin}" for n in reversed(manifest["launches"])) + "}"
    text = (HERE / "elastic_gate_tb.sv.in").read_text()
    for key, value in dict(TOP=manifest["top"], CAPTURE=manifest["captures"][0],
                           CLOCKS=bus("CLK"), PINS=bus("D"),
                           PARAMETERS="\n".join(parameters + ["`endif"]),
                           ANNOTATIONS="\n".join(annotations + ["`endif"])).items():
        text = text.replace("@" + key + "@", value)
    (dest / "elastic_gate_tb.sv").write_text(text)
    names += ["wave_boundary.sv", "elastic_gate_tb.sv", "cases.json"]
    report = dict(layout=tile, source_pin=ref["launches"][0], corners=corners,
                  sha256={filename: digest(dest / filename) for filename in names})
    (dest / "manifest.json").write_text(json.dumps(report, indent=2) + "\n")
    print(dest)


if __name__ == "__main__":
    for name, args in TILES.items():
        prepare(name, *args)
