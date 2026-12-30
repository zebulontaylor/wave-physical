"""Route a programmable strobe with a trial and retune it on the extracted layout."""

import argparse
from pathlib import Path

from . import ROOT, read, route, screen
from .measure import measure, script
from calibration import divider, programmable
from sensor.check import check as check_sensor
from timing.window import integer


def evaluate(row, clock, period):
    """Endpoint times already include both trees. Phase only limits the edge index."""
    k = clock["capture_cycles"]
    guard = clock["jitter_ps"], clock["drift_ppm"]
    delta = divider.error(period, *guard)
    short, long = period - delta, period + delta
    half = period // 2 - divider.error(period // 2, *guard)
    lo = -row["clock"]["launch_minus_capture_max_ps"]
    hi = -row["clock"]["launch_minus_capture_min_ps"]
    phase = (lo + hi) // 2
    lo -= row.get("phase_error_ps", 0)
    hi += row.get("phase_error_ps", 0)
    need = row["needs_fs"]
    slacks = dict(setup=1000 * k * short - need["setup"],
                  hold=-1000 * (k - 1) * long - need["hold"],
                  internal=1000 * short - need["internal"],
                  directional=1000 * short - need["directional"],
                  launch_setup=1000 * (half - delta) - need["launch_setup"],
                  launch_hold=1000 * half - need["launch_hold"],
                  clock=2000 * half - need["pulse"],
                  phase=500 * short - max(-1000 * lo, 1000 * hi + 1))
    if "strobe" in need:
        slacks["strobe"] = 1000 * half - need["strobe"]
        # The pulse floor uses period units. Apply the reserve to each half-cycle.
        slacks["clock"] //= 2
    limiting = min(slacks, key=slacks.get)
    reserve = slacks[limiting]
    return dict(code=row["code"], period_ps=period, phase_ps=phase, phase_min_ps=lo,
                phase_max_ps=hi, capture_ps=k * period + phase, short_ps=short,
                long_ps=long, short_half_ps=half, margins_fs=slacks, margin_fs=reserve,
                limiting_check=limiting, passed=reserve >= 1000 * clock["margin_ps"])


def select(name, rows, table):
    if [row["code"] for row in rows] != list(range(8)):
        raise ValueError(f"{name}: missing or reordered code")
    original = table["scenarios"][name[:2]]["point"]
    original_check = None
    if original is not None:
        integer(original["code"], "strobe code", 0)
        integer(original["period_ps"], "selected period", 1)
        if (original["code"] >= 8 or original["period_ps"] > 25600
                or original["period_ps"] % table.get("original_step_ps", table["step_ps"])):
            raise ValueError(f"{name}: invalid strobe preset")
        original_check = evaluate(rows[original["code"]], table, original["period_ps"])
    for row in rows:
        row["point"] = row["closest"] = None
        for period in range(table["step_ps"], 25601, table["step_ps"]):
            point = evaluate(row, table, period)
            if not row["closest"] or point["margin_fs"] > row["closest"]["margin_fs"]:
                row["closest"] = point
            if point["passed"] and not row["point"]:
                row["point"] = point
    point = min((r["point"] for r in rows if r["point"]),
                key=lambda p: (p["period_ps"], -p["margin_fs"]), default=None)
    closest = max((r["closest"] for r in rows), key=lambda p: p["margin_fs"])
    return dict(corner=name, point=point, original=original, original_check=original_check,
                closest=closest, rejected_by=None if point else closest["limiting_check"], codes=rows)


def analyze(trial, path, out, table, spec, inventory, libs, folder, area):
    source = trial / "route" / spec["top"]
    timing = read(source / "timing.json")
    guard, = {r["guard_ps"] for c in timing["corners"] for r in c["internal"]}
    clock = {k: table[k] for k in ("step_ps", "margin_ps", "jitter_ps", "drift_ppm", "capture_cycles",
                                   "ocv_ppm")}
    sensor_path = ROOT / "sensor/results.json"
    sensor = read(sensor_path)
    check_sensor(sensor)
    if any(sensor["sha256"][p.name] != spec["sha256"][p.name] for p in libs.values()):
        raise ValueError("sensor and datapath use different cell libraries")
    if sensor["uncertainty_ps"] != timing["uncertainty_ps"]:
        raise ValueError("sensor and datapath uncertainties differ")
    script(folder / "measure.tcl")
    scenarios = {}
    for name, lib in libs.items():
        rows = measure(folder, lib, inventory, guard, timing["uncertainty_ps"], name)
        result = select(name, rows, table)
        scenarios[name[:2]] = result
        point = result["point"] or result["closest"]
        status = "selected" if result["point"] else "rejected"
        print(f"{name} {status} code {point['code']} at {point['period_ps']} ps, "
              f"{point['limiting_check']} margin {point['margin_fs']} fs", flush=True)
    paths = [folder / f for f in ("routed.v", "routed.spef", "cells.v", "openroad.log", "measure.tcl",
                                  "route.tcl", "equivalence.json")]
    paths += [out / spec["top"] / f for f in ("mapped.v", "wave_strobe.v")]
    paths.extend(libs.values())
    hashes = {p.name: screen.digest(p) for p in paths}
    hashes.update({"programmable.json": screen.digest(path), "sensor.json": screen.digest(sensor_path),
                   "trial.json": screen.digest(source / "trial.json")})
    if table != read(path) or spec != read(source / "trial.json") or sensor != read(sensor_path):
        raise ValueError("input report changed during routing or extraction")
    report = dict(clock, top=spec["top"], integrated=True, sample_at_edge=True, area_um2=area,
                  area_delta_um2=area - spec["area_um2"], scenarios=scenarios,
                  route=dict(routed=1, drc=0, antenna=0), sha256=hashes,
                  uncertainty_ps=timing["uncertainty_ps"], guard_ps=guard,
                  original_feasible=all(r["original_check"] and r["original_check"]["passed"]
                                        for r in scenarios.values()))
    report = programmable.program(report, sensor)
    pending = out / "integrated.json.tmp"
    screen.dump(pending, report)
    pending.replace(out / "integrated.json")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trial", required=True, type=Path)
    parser.add_argument("--programmable", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    trial, out = args.trial.resolve(), args.out.resolve()
    path = args.programmable.resolve()
    try:
        table = read(path)
        manifest, = (trial / "route").glob("*_wave/trial.json")
        spec = read(manifest)
        for key in ("step_ps", "margin_ps", "jitter_ps", "drift_ppm", "capture_cycles", "ocv_ppm"):
            integer(table[key], key, 0)
        if (table["capture_cycles"] not in (2, 3) or table["drift_ppm"] >= 1_000_000
                or not 2 <= table["step_ps"] <= 25600 or table["step_ps"] % 2):
            raise ValueError("invalid cycle count, drift or period grid")
        if table["ocv_ppm"] != 0:
            raise ValueError("provide the nominal strobe table for joint timing")
        if any(table["sha256"][key] != spec["sha256"][key]
               for key in ("routed.v", "timing.json", "summary.json")):
            raise ValueError("programmable table belongs to a different trial")
        if table["sha256"]["strobe.json"] != screen.digest(ROOT / "strobe/results.json"):
            raise ValueError("strobe characterization changed")
        if ("sensor.json" in table["sha256"]
                and table["sha256"]["sensor.json"] != screen.digest(ROOT / "sensor/results.json")):
            raise ValueError("sensor characterization changed")
        analyze(trial, path, out, table, *route(trial, out))
    except (ValueError, TypeError, OSError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
