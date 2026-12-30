#!/usr/bin/env python3
"""Check bridge timing and the remaining falling-edge enable budget."""

import argparse
import math
from pathlib import Path

from analyze import (HERE, LIB, MANIFEST, OUT, ROOT, STRESS, UNCERTAINTY_PS,
                     check_annotation, check_pulses, digest, dump, electrical,
                     read, report, run, verify_route)
from calibration.divider import error

TOP = "wave_clock_bridge"
TABLES = ROOT.parent / "wave-eda/calibration/pvt"
PRESETS = ("table.json", "tile_r3.json", "binary_dot.json")


def budget(row, period, jitter=5, drift=1000):
    short = period - error(period, jitter, drift)
    half = period // 2 - error(period // 2, jitter, drift)
    return dict(period_ps=period, setup_ps=short - row["data_floor_ps"],
                hold_ps=row["hold_slack_ps"], pulse_ps=half - math.ceil(row["pulse_floor_ps"] / 2),
                reset_ps=half - max(row["inputs"]["rst"].values()),
                gate_budget_ps=half - row["late_output_ps"] - UNCERTAINTY_PS)


def summarize(corners, presets=PRESETS):
    results = {}
    supported = {c for c, item in read(MANIFEST)["corners"].items() if item["in_range"]}
    for name in presets:
        table = read(TABLES / name)
        if not table["feasible"] or table["design"] in results:
            raise ValueError(f"no clock table for {name}")
        grid = {}
        for entry in table["entries"]:
            for corner in entry["corners"]:
                if corner in grid:
                    raise ValueError(f"multiple codes for {corner} in {name}")
                grid[corner] = {p: budget(row, entry["period_ps"], table["jitter_ps"], table["drift_ppm"])
                                for p, row in corners[corner].items()}
        if grid.keys() != supported:
            raise ValueError(f"unmatched operating points for {name}")
        results[table["design"]] = grid
    return results


def measure(source, out, lib, percent, clocks, groups):
    out.mkdir(parents=True, exist_ok=True)
    run(["sta", "-threads", "1", "-no_init", "-exit", str(HERE / "bridge.tcl")], out, "sta.log",
        WAVE_CLOCK_PORT="tile_clk", TOP=TOP, NETLIST=str(source / "routed.v"),
        LIB=str(lib), PERCENT=str(percent), PARASITICS=str(source / "routed.spef"))
    check_annotation(out / "parasitics.rpt")
    if "Warning:" in (out / "sta.log").read_text() or (out / "period.rpt").stat().st_size:
        raise ValueError(f"inspect bridge constraints in {out}")
    pulse = check_pulses(out / "pulse.rpt", clocks, UNCERTAINTY_PS, derated=bool(percent))
    row = report.summarize(out / "paths.tsv", groups)
    outputs = row.pop("outputs")
    row.update(late_output_ps=max(port["late_ps"] for port in outputs.values()),
               pulse_checks=pulse["checks"], pulse_floor_ps=pulse["min_period_ps"], **electrical(out))
    return row


def bridge(base):
    info = verify_route(base, TOP)
    original = read(base / "results.json")[TOP]
    if original["rtl_sha256"] != digest(report.RTL):
        raise ValueError("bridge RTL differs from the measured route")
    for name in ("routed.v", "routed.spef"):
        if info["sha256"][name] != original["sha256"][name]:
            raise ValueError("bridge differs from the calibrated reference")
    module = read(base / TOP / "mapped.json")["modules"][TOP]
    clocks, groups = report.inventory(module, TOP)
    source = base / "route" / TOP
    libs = read(MANIFEST)["corners"]
    corners = {}
    for c, item in libs.items():
        lib = LIB / item["file"]
        if digest(lib) != item["sha256"]:
            raise ValueError(f"{c} library changed")
        corners[c] = {str(p): measure(source, OUT / "bridge" / c / str(p), lib, p, clocks, groups)
                      for p in STRESS}
        print(c, budget(corners[c]["5"], 10000), flush=True)
    files = [MANIFEST, HERE / "limits.tcl", HERE / "bridge.tcl", ROOT / "clock/measure.tcl",
             *(TABLES / name for name in PRESETS)]
    info.update(corners=corners, inputs={p.name: digest(p) for p in files},
                uncertainty_ps=UNCERTAINTY_PS, rtl_sha256=original["rtl_sha256"],
                sta=(OUT / "bridge" / next(iter(libs)) / "0/sta.log").read_text().split(" Copyright")[0])
    dump(OUT / "bridge.json", info)
    return corners


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bridge", nargs="?", type=Path, help="rerun STA on this clock build")
    parser.add_argument("--tables", nargs="+", type=Path, default=PRESETS,
                        help="preset tables relative to wave-eda/calibration/pvt")
    args = parser.parse_args()
    corners = bridge(args.bridge.resolve()) if args.bridge else read(HERE / "bridge.json")["corners"]
    for design, rows in summarize(corners, args.tables).items():
        for p in ("0", "1", "5"):
            print(design, p, {k: min(r[p][k] for r in rows.values())
                               for k in ("setup_ps", "hold_ps", "pulse_ps", "reset_ps", "gate_budget_ps")})
