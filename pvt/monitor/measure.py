#!/usr/bin/env python3
"""Time one four-tap layout with the pinned libraries and export its gate models."""

import argparse
import csv
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "gate")]
from gate import models, trial
from pvt.monitor import check
from pvt.monitor.route import HERE, OUT, TOP
from pvt.taps.measure import sta
from sensor.check import REFERENCE_PS, UNCERTAINTY_PS
import screen


def io_timing(work):
    if (work / "io_limits.rpt").read_text().strip():
        raise ValueError(f"electrical limit at {work}")
    with (work / "io.tsv").open() as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    pins = ["launch/D"] + [f"taps[{i}]" for i in range(4)]
    expected = {(p, s, e) for p in pins for s in ("min", "max") for e in ("rise", "fall")}
    if len(rows) != len(expected) or {(r["pin"], r["sense"], r["edge"]) for r in rows} != expected:
        raise ValueError(f"{work}: incomplete I/O timing")

    def worst(probe, sense):
        return math.floor(min(float(r["slack_ps"]) for r in rows
                              if (r["pin"] == "launch/D") == probe and r["sense"] == sense))

    return dict(probe_min_ps=UNCERTAINTY_PS - worst(True, "min"),
                probe_max_ps=worst(True, "max") - UNCERTAINTY_PS,
                taps_early_ps=worst(False, "min"), taps_late_ps=REFERENCE_PS - worst(False, "max"))


def measure(base):
    mapped = base / TOP
    route = base / "route" / TOP
    gate = base / "gate"
    libs = json.loads(check.MANIFEST.read_text())["corners"]
    pins, logic, clocks = screen.inventory(mapped, TOP, (1, 4, 0))
    cells = trial.inventory((route / "routed.v").read_text())
    proof = json.loads((route / "equivalence.json").read_text())
    files = [mapped / "mapped.v", route / "routed.v", route / "routed.spef", route / "route.tcl",
             HERE / "measure.tcl", ROOT / "scripts/measure.tcl", ROOT / "gate/export.tcl"]
    hashes = {os.path.relpath(p, ROOT) if p.name == "measure.tcl" else p.name:
              screen.digest(p) for p in files}
    source, = [name for name in check.CORE_UM if screen.digest(HERE / name) == hashes["mapped.v"]]
    if ((route / "mapped.sha256").read_text().split()[0] != hashes["mapped.v"]
            or not proof["equivalent"] or proof["base_sha256"] != hashes["mapped.v"]
            or proof["edited_sha256"] != hashes["routed.v"]):
        raise ValueError("route or equivalence proof differs from the mapped source")
    log = (route / "openroad.log").read_text()
    area, = re.findall(r"^Design area ([0-9.]+) um\^2", log, re.M)
    if f"ROUTE top={TOP} routed=1 drc=0 antenna=0" not in log:
        raise ValueError("route failed")
    stats = json.loads((mapped / "stats.json").read_text())["design"]
    report = dict(**check.config(), top=TOP, source=source, proof=proof,
                  core_um=check.CORE_UM[source], area_um2=float(area), mapped_area_um2=stats["area"],
                  mapped_cells=stats["num_cells_by_type"], clock_sinks=len(clocks),
                  clock_buffers=sum(n.startswith("clkbuf_") for n in cells),
                  clock_dummy_loads=sum(n.startswith("clkload") for n in cells),
                  threads=4, or_seed=-1, corners={})
    info = dict(top=TOP, inputs=["probe"], output="taps", launches=["launch"],
                captures=check.TAPS, middles=[], annotation={}, source_sha256=hashes,
                route=os.path.relpath(route, ROOT))
    gate.mkdir(exist_ok=True)
    (gate / "manifest.json").unlink(missing_ok=True)
    (base / "bounds.json").unlink(missing_ok=True)
    (base / "rejected.json").unlink(missing_ok=True)
    timing = dict(uncertainty_ps=UNCERTAINTY_PS, corners=[])
    common_model = None
    errors = []
    for name, spec in libs.items():
        work = route / name
        lib = OUT.parent / "lib" / spec["file"]
        if screen.digest(lib) != spec["sha256"]:
            raise ValueError(f"{name}: Liberty hash mismatch")
        tagged, model = models.generate(lib, {kind for kind, _ in cells.values()})
        # No conditional arcs on this chain. One run covers the unmodified
        # Liberty paths, SDF export and separately loaded port checks.
        if tagged != lib.read_text() or (common_model is not None and model != common_model):
            raise ValueError(f"{name}: conditional arc or changed cell model")
        common_model = model
        sta(route, work, TOP, lib, HERE / "measure.tcl", INTERNAL="1")
        endpoints = screen.endpoints(work / "paths.tsv", pins)
        internal = screen.internals(work / "internal.tsv", logic, 20)
        timing["corners"].append(dict(name=name, endpoints=endpoints, internal=internal))
        pulse = screen.check_pulses(work / "pulse.rpt", clocks, UNCERTAINTY_PS)
        io = io_timing(work)
        raw = work / "raw.sdf"
        sdf, ann = trial.delays(raw.read_text(), cells, check.TAPS, model)
        target = gate / (name + ".sdf")
        target.write_text(sdf)
        ann.update(sdf_sha256=screen.digest(target), raw_sdf_sha256=screen.digest(raw))
        info["annotation"][name] = ann
        hashes[lib.name] = screen.digest(lib)
        row = dict(lib_sha256=hashes[lib.name], in_range=spec["in_range"], endpoints=endpoints,
                   pulse=pulse, io=io, sdf_sha256=ann["sdf_sha256"], annotation=ann)
        report["corners"][name] = row
        try:
            row.update(check.characterize(endpoints, pulse, io))
            print(name, row["capture_cycles"], row["guarded_margin_ps"], "ps", flush=True)
        except ValueError as exc:
            errors.append(f"{name}: {exc}")
            print(errors[-1], flush=True)
    sta_log = (route / next(iter(libs)) / "sta.log").read_text()
    tools = dict(yosys=proof["yosys"], openroad=log.splitlines()[0].strip(),
                 sta=sta_log.split(" Copyright")[0])
    if errors:
        screen.dump(base / "rejected.json", dict(report, sha256=hashes, tools=tools, errors=errors))
        raise ValueError("; ".join(errors))
    shutil.copyfile(route / "routed.v", gate / "routed.v")
    (gate / "cells.v").write_text(common_model)
    screen.dump(gate / "timing.json", timing)
    info["sha256"] = {f: screen.digest(gate / f) for f in ("routed.v", "cells.v", "timing.json")}
    hashes["timing.json"] = info["sha256"]["timing.json"]
    report["sha256"] = hashes | info["sha256"]
    report["tools"] = tools
    check.check(report)
    screen.dump(gate / "manifest.json", info)
    screen.dump(base / "bounds.json", report)
    print(base / "bounds.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", help="existing route under build/pvt/monitor")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_-]*", args.trial):
        parser.error("invalid trial name")
    try:
        measure(OUT / args.trial)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
