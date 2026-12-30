#!/usr/bin/env python3
"""Route, extract and characterize the retained SKY130 monitor for the clock controller."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "gate"))
import screen
from equiv.check import check as equivalence
from gate import trial
from sensor.check import (CORNERS, HERE, HOLD_CYCLES, REFERENCE_PS, SOURCE, UNCERTAINTY_PS,
                          check, classify)

TOP = SOURCE.stem
CORE_UM = 45


def io_timing(route, corner, lib):
    """Use zero external delays to measure the available port timing budget."""
    work = route / corner
    screen.run(["sta", "-no_init", "-exit", str(HERE / "io.tcl")], work, "io.log",
               LIB=str(lib), NETLIST=str(route / "routed.v"), PARASITICS=str(route / "routed.spef"))
    if "Warning:" in (work / "io.log").read_text() or (work / "io_limits.rpt").read_text().strip():
        raise ValueError(f"inspect {work} IO timing")
    with (work / "io.tsv").open() as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    expected = {(p, s, e) for p in ("launch/D", "taps[0]", "taps[1]")
                for s in ("min", "max") for e in ("rise", "fall")}
    if len(rows) != len(expected) or {(r["pin"], r["sense"], r["edge"]) for r in rows} != expected:
        raise ValueError(f"{corner} incomplete IO constraints")

    def worst(probe, sense):
        return math.floor(min(float(r["slack_ps"]) for r in rows
                              if (r["pin"] == "launch/D") == probe and r["sense"] == sense))

    return dict(probe_min_ps=UNCERTAINTY_PS - worst(True, "min"),
                probe_max_ps=worst(True, "max") - UNCERTAINTY_PS,
                taps_early_ps=worst(False, "min"), taps_late_ps=REFERENCE_PS - worst(False, "max"))


def export(route, out, libs, cells, summary):
    out.mkdir()
    info = dict(top=TOP, inputs=["probe"], output="taps", launches=["launch"],
                captures=["sample0", "sample1"], middles=[], annotation={},
                source_sha256=summary["sha256"], route=os.path.relpath(route, ROOT))
    model = None
    for corner, lib in libs.items():
        generated = trial.export(route, out, corner, lib, cells, info)
        if model is not None and model != generated:
            raise ValueError(f"sensor model changed in {corner}")
        model = generated
    for filename in ("routed.v", "timing.json"):
        shutil.copyfile(route / filename, out / filename)
    (out / "cells.v").write_text(model)
    info["sha256"] = {p: screen.digest(out / p) for p in ("routed.v", "cells.v", "timing.json")}
    screen.dump(out / "manifest.json", info)
    return info


def build(name):
    base = ROOT / "build/sensor" / name
    mapped = base / TOP
    route = base / "route" / TOP
    base.mkdir(parents=True)
    mapped.mkdir()
    pdk = Path(os.environ["SKY130HD"]).resolve()
    libs = {c: pdk / f"{screen.PREFIX}{c}.lib" for c in CORNERS}
    tt = libs[CORNERS[0]]
    inputs = [SOURCE, HERE / "io.tcl", *libs.values()]
    hashes = {p.name: screen.digest(p) for p in inputs}

    # A Boolean re-optimization could erase the entire open delay chain.
    shutil.copyfile(SOURCE, mapped / "mapped.v")
    (mapped / "map.ys").write_text(f'''read_liberty -lib -ignore_miss_func "{tt}"
read_verilog -noautowire mapped.v
hierarchy -check -top {TOP}
check -assert
tee -o stats.json stat -json -liberty "{tt}"
write_json mapped.json
''')
    screen.run(["yosys", "map.ys"], mapped, "yosys.log")
    subprocess.run([ROOT / "route/run.sh", "--top", TOP], check=True, env={
        **os.environ, "WAVE_BUILD_DIR": str(base), "WAVE_CORE_UM": str(CORE_UM),
        "WAVE_CLOCK_PORT": "clk", "WAVE_LAUNCH_STAGES": "0"})
    args = argparse.Namespace(routed=True, uncertainty_ps=UNCERTAINTY_PS, guard_ps=20)
    summary = screen.screen(args, "delay_sensor", "wave", libs, build=base,
                            source=SOURCE, expected_counts=(1, 2, 0))
    proof = equivalence(TOP, mapped / "mapped.v", route / "routed.v", tt, routed=True)
    screen.dump(route / "equivalence.json", proof)
    log = (route / "openroad.log").read_text()
    area = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.M)
    if len(area) != 1 or f"ROUTE top={TOP} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("expected a clean route and pre-filler area")

    cells = trial.inventory((route / "routed.v").read_text())
    gate = export(route, base / "gate", libs, cells, summary)
    timing = json.loads((route / "timing.json").read_text())
    corners = {}
    for corner in timing["corners"]:
        label = corner["name"]
        result = summary["corners"][label]
        pulse = result["pulse"]
        readings = classify(corner["endpoints"], pulse["min_period_ps"])
        corners[label[:2]] = dict(**readings, pulse=pulse, endpoints=corner["endpoints"],
                                  internal=corner["internal"], io=io_timing(route, label, libs[label]),
                                  slew_or_cap_violations=result["slew_or_cap_violations"])

    for path in inputs:
        if screen.digest(path) != hashes[path.name]:
            raise ValueError(f"changed during build: {path}")
    hashes.update(summary["sha256"])
    hashes.update(gate["sha256"])
    hashes.update({tag + ".sdf": v["sdf_sha256"] for tag, v in gate["annotation"].items()})
    hashes["route.tcl"] = screen.digest(route / "route.tcl")
    stats = json.loads((mapped / "stats.json").read_text())["design"]
    tools = dict(yosys=proof["yosys"], openroad=log.splitlines()[0].strip(),
                 sta=(route / CORNERS[0] / "sta.log").read_text().split(" Copyright")[0])
    report = dict(top=TOP, reference_ps=REFERENCE_PS, uncertainty_ps=UNCERTAINTY_PS,
                  hold_cycles=HOLD_CYCLES, tools=tools, core_um=CORE_UM, or_seed=-1, threads=4,
                  area_um2=float(area[0]), mapped_area_um2=stats["area"],
                  clock_sinks=summary["flops"], clock_buffers=sum(n.startswith("clkbuf_") for n in cells),
                  clock_dummy_loads=sum(n.startswith("clkload") for n in cells),
                  delay_cells=stats["num_cells_by_type"][screen.PREFIX + "dlygate4sd3_1"],
                  inverters=stats["num_cells_by_type"][screen.PREFIX + "inv_1"],
                  sha256=hashes, annotation=gate["annotation"], corners=corners)
    check(report)
    screen.dump(base / "results.json", report)
    print(base / "results.json")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", help="fresh subdirectory under build/sensor/")
    args = parser.parse_args()
    if not os.getenv("SKY130HD") or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", args.name):
        parser.error("set SKY130HD and choose a trial name with letters, digits, _ or -")
    try:
        build(args.name)
    except subprocess.CalledProcessError as exc:
        sys.exit(exc.returncode)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
