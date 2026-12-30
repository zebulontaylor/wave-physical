"""Qualify one routed single-rail dot product with a fixed schedule and read delay."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from surfing.compile_dot.fast_dot import read, stimuli
from surfing.wires.report import digest

from . import check, pulse_check, pulse_schedule, schedule, spice
from .map import TT
from .route import OPENROAD, write_json


def replay_schedule(variant, name, step_ps):
    """Bind a saved operating point to its exact mapped circuit and wires."""
    folder = Path(__file__).parent / "evidence"
    route = read(variant / "route/summary.json")["sha256"]
    entry = read(folder / "optimized.json").get(name)
    if entry is not None:
        matched = entry["route"]["sha256"] == route
    else:
        entry = read(folder / "rejected.json").get(name)
        if entry is None:
            raise ValueError(f"unknown archived trial {name}")
        matched = (entry["mapped_sha256"] == route["mapped.v"] and
                   entry["spef_sha256"] == route["design.spef"])
    if not matched:
        raise ValueError("the archived schedule requires its original route")
    if step_ps != entry["training"]["step_ps"]:
        raise ValueError("replay uses the archived simulation step")
    return entry["schedule"]


def plan(variant, liberty, period_ps=None, guard_ps=30, advance_ps=110, eval_width_ps=250,
         *, calibrated=False, paired=True):
    """Use the same coupled network for delay estimates and both transients."""
    routed = variant / "route"
    if digest(liberty) != read(routed / "summary.json")["platform_sha256"][TT]:
        raise ValueError("timing library differs from the physical run")
    data = (variant / "design.json", liberty, routed / "design.spef")
    if "evaluates" in read(variant / "design.json"):
        # FAST drives the recharge device and the long-channel assist. The
        # extra lead keeps the evaluation pulse inside the local FAST pulse.
        caps = [1.4, 1.4, 3.4]
        bounds = pulse_schedule.estimate(*data, cap_ff=caps, paired=paired)
        timing = pulse_schedule.choose(bounds, period_ps=period_ps, guard_ps=guard_ps,
                                        advance_ps=advance_ps, eval_width_ps=eval_width_ps,
                                        calibrated=calibrated)
        timing["estimated_pin_caps_ff"] = dict(zip(("D", "E", "FAST"), caps))
        return timing
    return schedule.choose(schedule.estimate(*data), period_ps=period_ps, guard_ps=guard_ps)


def burst(variant, timing, folder, rows, read_ps, step_ps, measure_only):
    words, expected = map(list, zip(*rows))
    if measure_only:
        with TemporaryDirectory() as temp:
            meta = spice.prepare(variant, timing, Path(temp) / "replay", words, step_ps=step_ps)
        if meta != read(folder / "meta.json") or any(
                digest(folder / name) != value for name, value in meta["sha256"].items()):
            raise ValueError(f"simulation inputs changed in {folder}")
    else:
        meta = spice.prepare(variant, timing, folder, words, step_ps=step_ps)
        spice.simulate(folder)
    measure = pulse_check.measure if "eval_ps" in timing else check.measure
    result = measure(meta, folder / "trace.raw", read_ps)
    if result["expected_words"] != expected or (read_ps is not None and result["read_ps"] != read_ps):
        raise ValueError("incorrect dot product reference or read delay")
    if result["verdict"] == "pass" and (
            result["observed_words"] != expected or result["errors"] or
            min(result["margin_ps"]) < check.READ_GUARD_PS or result["occupied_pj"] is None):
        raise ValueError("incomplete passing burst")
    result.update(sha256=meta["sha256"], interconnect=meta["interconnect"],
                  corner=meta["corner"], step_ps=meta["step_ps"], supply_v=meta["supply_v"])
    path = folder / "results.json"
    if measure_only:
        if path.exists() and read(path) != result:
            raise ValueError(f"measurement changed in {folder}")
    else:
        write_json(path, result)
    return result


def run(variant, out, timing, step_ps, measure_only=False, *, train_only=False):
    from .evidence import inventory

    route, parts = inventory(variant)
    result = dict(route=route, parts=parts, schedule=timing, banks=read(variant / "design.json")["banks"])
    if (variant / "balance.json").exists():
        result["balance"] = read(variant / "balance.json")
    if not measure_only:
        out.mkdir(parents=True)
        write_json(out / "schedule.json", timing)
    elif read(out / "schedule.json") != timing:
        raise ValueError("timing parameters changed")
    vectors = stimuli()
    read_ps = None
    for role, source in (("training", "carry"), ("fresh", "fresh")):
        report = burst(variant, timing, out / role, vectors[source], read_ps, step_ps, measure_only)
        result[role] = report
        print(role, report["verdict"], report["errors"], "read", report["read_ps"], "ps", flush=True)
        if train_only:
            # A training trace can calibrate the next trial but earns no throughput.
            result["verdict"] = "training" if report["verdict"] == "pass" else "fail"
            break
        if report["verdict"] != "pass":
            break
        read_ps = report["read_ps"]
    if not train_only:
        result["verdict"] = report["verdict"]
    if result["verdict"] == "pass":
        period = timing["period_ps"]
        result.update(gdots_s=1000 / period, gdots_s_mm2=1e9 / (route["core_area_um2"] * period))
        print(f'{result["gdots_s_mm2"]:.3f} Gdots/s/mm², {report["occupied_mw"]:.3f} mW')
    if measure_only:
        if result != read(out / "results.json"):
            raise ValueError("summary differs from the measured reports")
    else:
        write_json(out / "results.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path, help="mapped design with a completed route/")
    parser.add_argument("out", type=Path, help="a fresh trial directory")
    parser.add_argument("--liberty", type=Path, default=Path(os.environ.get(
        "SKY130HD", OPENROAD / "test/sky130hd")) / TT)
    parser.add_argument("--period", type=int, help="launch interval in ps, default is the timing bound")
    parser.add_argument("--guard", type=int, default=30, help="data stability guard in ps")
    parser.add_argument("--advance", type=int, default=110, help="minimum FAST lead over E in ps")
    parser.add_argument("--eval-width", type=int, default=250, help="evaluation root high time in ps")
    parser.add_argument("--calibrated-width", action="store_true",
                        help="use a measured E width below 180 ps for a new transient trial")
    parser.add_argument("--step", type=int, default=5, help="ngspice maximum step in ps")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--calibrate", type=Path, metavar="TRAINING",
                        help="derive two-bank phase offsets from a previous routed training burst")
    source.add_argument("--fit-banks", type=Path, metavar="TRAINING",
                        help="fit all banks using the evaluation width and leads of a routed training burst")
    source.add_argument("--repair-banks", type=Path, metavar="TRIAL",
                        help="refit bank timing from training, comparison and available challenge traces")
    source.add_argument("--replay", metavar="NAME",
                        help="use a saved schedule from optimized.json or rejected.json")
    parser.add_argument("--measure-only", action="store_true", help="rebuild decks and remeasure stored samples")
    parser.add_argument("--train-only", action="store_true", help="stop after the eight carry inputs")
    parser.add_argument("--plan-only", action="store_true", help="print the timing estimate and exit")
    args = parser.parse_args()
    if args.calibrated_width and (args.replay or args.calibrate or args.fit_banks or args.repair_banks):
        parser.error("the selected schedule supplies its own E width")
    saved = read(args.out / "schedule.json") if args.measure_only and not args.replay else None
    if args.replay:
        if args.period is not None:
            parser.error("replay uses the archived period")
        try:
            timing = replay_schedule(args.variant, args.replay, args.step)
        except ValueError as error:
            parser.error(str(error))
    elif args.calibrate or args.fit_banks or args.repair_banks:
        from .calibrate import derive
        from . import fit_banks

        if not args.period and (args.calibrate or not args.plan_only):
            parser.error("specify --period in ps for the calibrated trial")
        training = args.repair_banks / "training" if args.repair_banks else args.calibrate or args.fit_banks
        meta = read(training / "meta.json")
        if meta["route_sha256"] != read(args.variant / "route/summary.json")["sha256"]:
            parser.error("training and replay must use the same routed circuit")
        if meta["corner"] != "tt" or meta["step_ps"] != args.step:
            parser.error("calibration corner or timestep differs from replay")
        if args.fit_banks or args.repair_banks:
            if args.repair_banks:
                timing = fit_banks.fit_repair(args.repair_banks, args.period)
            else:
                timing = fit_banks.fit(args.fit_banks, args.period)
            options = dict(guard_ps=timing["guard_ps"],
                advance_ps=min(s["advance_ps"] for s in timing["stages"]),
                eval_width_ps=timing["eval_width_ps"], calibrated=timing["eval_width_ps"] < 180)
            minimum = plan(args.variant, args.liberty, **options)["min_period_ps"]
            # Older fits retained only the bank-wide minimum, not the STA windows.
            if saved and minimum != saved["calibration"]["sta_min_period_ps"]:
                minimum = plan(args.variant, args.liberty, paired=False, **options)["min_period_ps"]
            timing["calibration"]["sta_min_period_ps"] = minimum
        else:
            timing = derive(args.calibrate, args.period)
            if (timing["guard_ps"] != args.guard or timing["eval_width_ps"] != args.eval_width
                    or any(e-p != args.advance for e, p in zip(timing["eval_ps"], timing["phases_ps"]))):
                parser.error("calibration preserves the original guards, E width and FAST lead")
    else:
        # Regenerate a saved bank-only training deck with its original estimator.
        paired = not saved or "relays" in saved["stages"][0]
        try:
            timing = plan(args.variant, args.liberty, args.period, args.guard, args.advance,
                          args.eval_width, calibrated=args.calibrated_width, paired=paired)
        except ValueError as error:
            parser.error(str(error))
    if args.plan_only:
        print(json.dumps(timing, indent=2))
        return 0
    print("period", timing["period_ps"], "ps, FAST roots", timing["phases_ps"], "ps", flush=True)
    result = run(args.variant, args.out, timing, args.step, args.measure_only, train_only=args.train_only)
    return int(result["verdict"] == "fail")


if __name__ == "__main__":
    raise SystemExit(main())
