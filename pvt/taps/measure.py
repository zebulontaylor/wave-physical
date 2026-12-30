#!/usr/bin/env python3
"""Characterize the standalone and integrated routed sensors with each pinned library."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "gate")]
from gate import models, trial
from pvt.taps import check
from sensor import build, integrated
from sensor.check import CORNERS, PERIOD_ERROR_PS, REFERENCE_PS, UNCERTAINTY_PS
import screen

OUT = ROOT / "build/pvt/taps"
LIB = OUT.parent / "lib"


def stage(base, top, archive, work):
    source = base / "route" / top
    work.mkdir(parents=True, exist_ok=True)
    for path in [base / top / "mapped.v", source / "routed.v", source / "routed.spef"]:
        if screen.digest(path) != archive["sha256"][path.name]:
            raise ValueError(f"route differs from the control: {path}")
        shutil.copyfile(path, work / path.name)


def sta(route, work, top, lib, script, **env):
    work.mkdir(parents=True, exist_ok=True)
    screen.run(["sta", "-threads", "1", "-no_init", "-exit", str(script)], work, "sta.log",
               TOP=top, WAVE_CLOCK_PORT="clk", LIB=str(lib), NETLIST=str(route / "routed.v"),
               PARASITICS=str(route / "routed.spef"), **env)
    screen.check_annotation(work / "parasitics.rpt")
    if "Warning:" in (work / "sta.log").read_text() or (work / "limits.rpt").read_text().strip():
        raise ValueError(f"inspect warnings or electrical limits in {work}")


def standalone(route, corner, lib, inventory, cells, gate):
    work = route / corner
    pins, logic, clocks = inventory
    # The sensor has no conditional arcs. Verify that the propagation model
    # requires no Liberty edits so one STA run supplies both timing and SDF.
    tagged, model = models.generate(lib, {kind for kind, _ in cells.values()})
    if tagged != lib.read_text():
        raise ValueError("unexpected conditional arc on sensor path")
    sta(route, work, build.TOP, lib, ROOT / "gate/export.tcl", INTERNAL="1")
    endpoints = screen.endpoints(work / "paths.tsv", pins)
    timing = dict(name=corner, endpoints=endpoints,
                  internal=screen.internals(work / "internal.tsv", logic, 20))
    pulse = screen.check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY_PS)
    io = build.io_timing(route, corner, lib)
    raw = work / "raw.sdf"
    sdf, annotation = trial.delays(raw.read_text(), cells, ["sample0", "sample1"], model)
    gate.mkdir(parents=True, exist_ok=True)
    target = gate / (corner + ".sdf")
    target.write_text(sdf)
    (gate / "cells.v").write_text(model)
    annotation.update(sdf_sha256=screen.digest(target), raw_sdf_sha256=screen.digest(raw))
    row = dict(lib_sha256=screen.digest(lib), sdf_sha256=annotation["sdf_sha256"],
               endpoints=endpoints, pulse=pulse, io=io, **check.characterize(endpoints, pulse, io))
    return row, annotation, timing


def joint(route, corner, lib, percent, clocks, groups):
    """Retain negative ordinary slacks and unresolved taps for rejected points."""
    work = route / corner / str(percent)
    sta(route, work, integrated.TOP, lib, integrated.HERE / "interface.tcl", PERCENT=str(percent))
    if (work / "period.rpt").stat().st_size:
        raise ValueError(f"unmodeled minimum period in {work}")
    pulse = screen.check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY_PS, derated=bool(percent))
    integrated.clock.summarize(work / "paths.tsv", groups)
    with (work / "paths.tsv").open() as f:
        paths = {(r["pin"], r["sense"], r["edge"]): math.floor(float(r["slack_ps"]))
                 for r in csv.DictReader(f, delimiter="\t") if r["group"] == "reg"}
    taps = {"sensor_sample0/D", "sensor_sample1/D"}
    bounds = {f"{pin.removeprefix('sensor_')}:{edge}":
              [paths[pin, "min", edge], REFERENCE_PS - paths[pin, "max", edge]]
              for pin in sorted(taps) for edge in ("rise", "fall")}
    ordinary = {key: min(slack for (pin, sense, _), slack in paths.items()
                         if pin not in taps and sense == check_type) - allowance - UNCERTAINTY_PS
                for key, check_type, allowance in (("setup_ps", "max", PERIOD_ERROR_PS),
                                                   ("hold_ps", "min", 0))}
    return dict(controller=ordinary, pulse_checks=pulse["checks"], pulse_floor_ps=pulse["min_period_ps"],
                tap_bounds_ps=bounds, **check.evaluate(bounds))


def measure(monitor, combined, controls):
    original = json.loads(check.CONTROL.read_text())
    reference = json.loads(check.JOINT.read_text())
    libs = json.loads(check.MANIFEST.read_text())["corners"]
    route, pair = OUT / "route", OUT / "joint"
    stage(monitor, build.TOP, original, route)
    stage(combined, integrated.TOP, reference, pair)
    inventory = screen.inventory(monitor / build.TOP, build.TOP, (1, 2, 0))
    cells = trial.inventory((route / "routed.v").read_text())
    module = json.loads((combined / integrated.TOP / "mapped.json").read_text())["modules"][integrated.TOP]
    module["ports"]["ref_clk"] = module["ports"].pop("clk")
    clocks, groups = integrated.clock.inventory(module, "wave_clock")
    if len(clocks) != 25 or len(groups["reg"]) != 23:
        raise ValueError("unexpected integrated clock or endpoint count")

    report = dict(**check.config(), corners={})
    timing = dict(uncertainty_ps=UNCERTAINTY_PS, corners=[])
    hashes = {name: screen.digest(route / name) for name in ("mapped.v", "routed.v", "routed.spef")}
    info = dict(top=build.TOP, inputs=["probe"], output="taps", launches=["launch"],
                captures=["sample0", "sample1"], middles=[], annotation={}, source_sha256=hashes,
                route=os.path.relpath(monitor / "route" / build.TOP, ROOT))
    # Keep the three control runs separate from the upstream files of the same name.
    for control, names in ((True, CORNERS), (False, (*CORNERS, *(c for c in libs if c not in CORNERS)))):
        dest = OUT / "controls" if control else OUT
        gate = dest / "gate"
        for name in names:
            spec = libs[name]
            lib = (controls if control else LIB) / spec["file"]
            key = "control_sha256" if control else "sha256"
            if screen.digest(lib) != spec[key]:
                raise ValueError(f"changed library: {lib}")
            label = "control_" + name if control else name
            row, ann, values = standalone(route, label, lib, inventory, cells, gate)
            if (row["lib_sha256"] != spec[key]
                    or screen.digest(gate / "cells.v") != original["sha256"]["cells.v"]):
                raise ValueError(f"{label} changed Liberty or sensor model")
            if name in CORNERS:
                expected = original["corners"][name[:2]]
                if (any(row[k] != expected[k] for k in ("endpoints", "pulse", "io"))
                        or values["internal"] != expected["internal"]
                        or ann != original["annotation"][name[:2]]):
                    raise ValueError(f"{label} differs from the original sensor")
            print(label, row["decision"], row["clk_code"], flush=True)
            if control:
                continue
            row["integrated"] = {str(p): joint(pair, name, lib, p, clocks, groups) for p in (0, 5)}
            if screen.digest(lib) != spec[key]:
                raise ValueError(f"library changed during measurement: {lib}")
            report["corners"][name] = row
            info["annotation"][name] = ann
            hashes[lib.name] = spec["sha256"]
            timing["corners"].append(values)

    shutil.copyfile(route / "routed.v", gate / "routed.v")
    screen.dump(gate / "timing.json", timing)
    hashes["timing.json"] = screen.digest(gate / "timing.json")
    info["sha256"] = {p: screen.digest(gate / p) for p in ("routed.v", "cells.v", "timing.json")}
    screen.dump(gate / "manifest.json", info)
    check.check(report)
    screen.dump(OUT / "results.json", report)
    print(OUT / "results.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--monitor", type=Path, default=ROOT / "build/sensor/monitor1")
    parser.add_argument("--combined", type=Path, default=ROOT / "build/sensor/joint1")
    parser.add_argument("--controls", type=Path, default=os.getenv("SKY130HD"))
    args = parser.parse_args()
    if not args.controls:
        parser.error("set SKY130HD or pass --controls with the original Liberty directory")
    measure(args.monitor.resolve(), args.combined.resolve(), args.controls.resolve())
