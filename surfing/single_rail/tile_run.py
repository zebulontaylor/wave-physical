"""Qualify one routed 2×2 tile with a shared pulse schedule and read delay."""

import argparse
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.wires.report import digest

from . import tile_check, tile_fit, tile_spice, tile_vectors
from .evidence import inventory
from .route import write_json


ROLES = ("training", "fresh", "challenge", "holdout")


def read(path):
    return json.loads(path.read_text())


def replay(variant, report=None):
    """Bind the saved operating point to the exact routed tile."""
    from . import tile_evidence

    route = read(variant / "route/summary.json")
    reports = (report,) if report else (tile_evidence.REPORT, tile_evidence.SPLIT_REPORT)
    for path in reports:
        if path.exists():
            saved = tile_evidence.read(path)
            if saved["route"] == route:
                return saved["schedule"], saved["read_ps"]
    raise ValueError("the archived schedule requires its original route")


def burst(variant, schedule, folder, rows, read_ps, *, reuse=False, resume=False,
          lock_path=tile_spice.TILE_LOCK):
    """Measure a full tile burst, rebuilding its deck before reusing a trace."""
    words, expected = map(list, zip(*rows))
    if reuse:
        with TemporaryDirectory() as temp:
            meta = tile_spice.prepare(variant, schedule, Path(temp) / "deck", words)
        if meta != read(folder / "meta.json") or any(
                digest(folder / name) != checksum for name, checksum in meta["sha256"].items()):
            raise ValueError(f"simulation inputs changed in {folder}")
    else:
        meta = tile_spice.prepare(variant, schedule, folder, words)

    if (meta["schedule"] != schedule or meta["words"] != words or meta["corner"] != "tt"
            or meta["supply_v"] != 1.8 or meta["temperature_c"] != 25 or meta["step_ps"] != 5):
        raise ValueError(f"incorrect tile inputs or operating conditions in {folder}")
    if not reuse:
        tile_spice.simulate(folder, lock_path=lock_path)
    report = tile_check.measure(meta, folder / "trace.raw", read_ps)
    if (report["expected_words"] != expected or report["fixed_read"] != (read_ps is not None)
            or (read_ps is not None and report["read_ps"] != read_ps)):
        raise ValueError(f"wrong arithmetic reference or read delay in {folder}")
    if report["verdict"] not in ("pass", "fail"):
        raise ValueError(f"unrecognized burst verdict in {folder}")
    if report["verdict"] == "pass" and (
            report["observed_words"] != expected or report["errors"]
            or report["read_ps"] is None or not math.isfinite(report["read_ps"])
            or not report["margin_ps"] or min(report["margin_ps"]) < 20
            or report["occupied_pj"] is None or report["occupied_mw"] is None):
        raise ValueError(f"incomplete passing burst in {folder}")
    report.update(sha256=meta["sha256"], interconnect=meta["interconnect"],
                  corner=meta["corner"], step_ps=meta["step_ps"], supply_v=meta["supply_v"],
                  temperature_c=meta["temperature_c"])
    path = folder / "results.json"
    if reuse and (path.exists() or not resume):
        if report != read(path):
            raise ValueError(f"measurement changed in {folder}")
    else:
        write_json(path, report)
    return report


def run(variant, out, schedule, roles=ROLES, *, resume=False, measure_only=False, expected_read_ps=None):
    """Train on the first burst and keep its read time fixed for all later words."""
    roles = tuple(roles)
    if not roles or roles != ROLES[:len(roles)]:
        raise ValueError("run a consecutive prefix starting with training")
    route, parts = inventory(variant)
    calibration = schedule.get("calibration", {})
    if calibration.get("route_sha256", route["sha256"]) != route["sha256"]:
        raise ValueError("calibration and replay must use the same routed tile")
    result = dict(route=route, parts=parts, schedule=schedule,
                  banks=read(variant / "design.json")["banks"])
    if resume or measure_only:
        if schedule != read(out / "schedule.json"):
            raise ValueError("schedule differs from the saved trial")
    else:
        out.mkdir(parents=True)
        write_json(out / "schedule.json", schedule)
    vectors = tile_vectors.stimuli()
    read_ps = None
    for role in roles:
        folder = out / role
        reuse = measure_only or (resume and folder.exists())
        print(f"{role} at {schedule['period_ps']} ps", flush=True)
        report = burst(variant, schedule, folder, vectors[role], read_ps, reuse=reuse, resume=resume)
        result[role] = report
        read_ps = report["read_ps"]
        print(role, report["verdict"], report["errors"], "read", read_ps, "ps", flush=True)
        if role == "training" and expected_read_ps is not None and read_ps != expected_read_ps:
            raise ValueError(f"trained read {read_ps} ps differs from archived read {expected_read_ps} ps")
        if report["verdict"] != "pass":
            result["verdict"] = "fail"
            break
    else:
        if roles == ROLES:
            period = schedule["period_ps"]
            result.update(verdict="pass", gtiles_s=1000 / period,
                          gtiles_s_mm2=1e9 / (route["core_area_um2"] * period),
                          gtiles_s_mm2_cell=1e9 / (route["cell_area_um2"] * period))
        else:
            result["verdict"] = "training" if len(roles) == 1 else "partial"
    path = out / "results.json"
    if measure_only:
        if result != read(path):
            raise ValueError("summary differs from the measured reports")
    else:
        write_json(path, result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path, help="mapped tile with a completed route/")
    parser.add_argument("out", type=Path, help="trial directory")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--schedule", type=Path, help="saved schedule.json")
    source.add_argument("--replay", action="store_true", help="use the archived tile schedule and route")
    parser.add_argument("--report", type=Path, help="select a specific archived report for --replay")
    source.add_argument("--fit", type=Path, metavar="TRAINING", help="fit from a training directory")
    source.add_argument("--repair", type=Path, metavar="TRIAL", help="refit from a previous trial")
    parser.add_argument("--period", type=int, help="target launch interval in ps for fitting")
    parser.add_argument("--roles", nargs="+", choices=ROLES, default=ROLES,
                        help="consecutive bursts starting with training")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--resume", action="store_true", help="verify prior bursts and continue")
    mode.add_argument("--measure-only", action="store_true", help="verify a saved trial without simulation")
    args = parser.parse_args()
    if args.period is not None and not (args.fit or args.repair):
        parser.error("--period requires --fit or --repair")
    if args.report is not None and not args.replay:
        parser.error("--report requires --replay")
    expected_read_ps = None
    if args.fit:
        schedule = tile_fit.fit(args.fit, args.period)
    elif args.repair:
        schedule = tile_fit.fit_repair(args.repair, args.period)
    elif args.schedule:
        schedule = read(args.schedule)
    elif args.replay:
        schedule, expected_read_ps = replay(args.variant, args.report)
    elif args.resume or args.measure_only:
        schedule = read(args.out / "schedule.json")
    else:
        schedule = tile_fit.initial(args.variant)
    result = run(args.variant, args.out, schedule, args.roles,
                 resume=args.resume, measure_only=args.measure_only, expected_read_ps=expected_read_ps)
    return int(result["verdict"] == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
