"""Fit and verify one routed single-rail dot at TT with a 5 ps maximum step.

Run from wave-physical. A closure report selects its audited winner. A
variant directory selects that route directly. Each fit gets a fresh
transient. Once a candidate passes calibration, freeze its schedule and
train a new read before replaying the other bursts and stress inputs.
"""

import argparse
from math import isfinite
import os
from pathlib import Path
from subprocess import CalledProcessError

from . import __main__ as trial
from . import check, qualification, stress, window_fit
from .route import write_json
from ..wires.report import digest


AREA_LIMIT = 2321.0
ENERGY_LIMIT_PJ = 7.040587
RESERVE_PS = 20


def _select(source):
    """Check the physical evidence and bind a closure winner to its score."""
    source = Path(source).resolve()
    if source.is_dir():
        return source, qualification._route(source), None
    closure = trial.read(source)
    name = closure["best"]
    if not name or name != Path(name).name or name in (".", ".."):
        raise ValueError("no valid closure winner")
    rows = [row for row in closure["variants"] if row["variant"] == name]
    variant = source.parent / name
    record = qualification._route(variant)
    route = record["route"]
    if (len(rows) != 1 or rows[0]["proved"] is not True or rows[0]["wiring"] != "extracted"
            or rows[0]["route_sha256"] != route["sha256"]
            or rows[0]["area_um2"] != round(route["cell_area_um2"], 6)
            or rows[0]["schedule_sha256"] != digest(variant / "schedule.json")):
        raise ValueError("closure winner disagrees with its route or schedule")
    projected = None
    if "trace_fit_sha256" in rows[0]:
        projected = variant / "trace_fit.json"
        if rows[0]["trace_fit_sha256"] != digest(projected):
            raise ValueError("closure winner disagrees with its projected schedule")
    return variant, record, projected


def _seed(variant, path, liberty):
    if path is not None:
        return window_fit._load(Path(path))
    path = variant / "schedule.json"
    if path.is_file():
        return window_fit._load(path)
    if liberty is None:
        liberty = Path(os.environ.get("SKY130HD", trial.OPENROAD / "test/sky130hd")) / trial.TT
    return trial.plan(variant, liberty, eval_width_ps=180)


def _screen(variant, folder, schedule, vectors, roles, attempt):
    """Keep each burst, including guard misses that can inform the next fit."""
    folder.mkdir()
    write_json(folder / "schedule.json", schedule)
    read_ps = None
    for role in roles:
        rows = vectors[qualification.ROLES[role]]
        burst = trial.burst(variant, schedule, folder / role, rows, read_ps,
                            qualification.STEP_PS, measure_only=False)
        read_ps = burst["read_ps"]
        attempt[role] = dict(verdict=burst["verdict"], errors=burst["errors"], read_ps=read_ps,
                             samples_sha256=burst["samples_sha256"])
        if (burst["corner"] != "tt" or burst["step_ps"] != qualification.STEP_PS
                or burst["guard_ps"] != qualification.DATA_GUARD_PS
                or burst["observed_words"] != burst["expected_words"]
                or set(burst["errors"]) - {"d", "window"}):
            raise ValueError(f"unusable {role} transient in {folder.name}")
    return all(attempt[role]["verdict"] == "pass" for role in roles)


def _tune(variant, out, record, report, *, schedule, trace, period, eval_width,
          lead, fit_all, attempts, liberty):
    roles = ["training", "fresh", "challenge"] if fit_all else ["training"]
    vectors = {qualification.ROLES[role]: window_fit.vectors(path)
               for role, path in window_fit.ROLES if role in roles}
    report["calibration_roles"] = roles
    seen = set()
    if trace is None:
        seed = _seed(variant, schedule, liberty)
        # Static plans can predict a smaller minimum leaf width than the
        # measured schedule permits. Only the fitted plan faces qualification.
        calibration = seed.get("calibration", {})
        if (seed["guard_ps"] != qualification.DATA_GUARD_PS
                or len(seed["stages"]) != len(record["banks"])
                or calibration.get("route_sha256", record["route"]["sha256"]) != record["route"]["sha256"]
                or "holdout" in calibration.get("traces", {})):
            raise ValueError("incompatible seed route, data guard or bank count")
        report["reused_roles"] = sorted(set(roles) | calibration.get("traces", {}).keys())
        trace = out / "seed"
        attempt = dict(folder=trace.name, period_ps=seed["period_ps"])
        report["attempts"].append(attempt)
        _screen(variant, trace, seed, vectors, roles, attempt)
    for index in range(1, attempts + 1):
        folder = out / f"fit{index:02d}"
        attempt = dict(folder=folder.name, source=str(trace))
        report["attempts"].append(attempt)
        fitted = window_fit.fit(trace, period, eval_width_ps=eval_width, lead_ps=lead,
                                training_only=not fit_all,
                                reserve_ps=RESERVE_PS * index if period is None else 0)
        source = fitted["calibration"]
        if (source["route_sha256"] != record["route"]["sha256"] or source["corner"] != "tt"
                or source["step_ps"] != qualification.STEP_PS or source["supply_v"] != 1.8
                or set(source["traces"]) != set(roles)):
            raise ValueError("expected the requested TT 5 ps traces from this route")
        qualification._schedule(dict(record, schedule=fitted))
        attempt.update(period_ps=fitted["period_ps"], eval_width_ps=fitted["eval_width_ps"])
        # Compare the driven edges and audit bounds, excluding trace provenance.
        signature = (fitted["period_ps"], fitted["eval_width_ps"], tuple(fitted["phases_ps"]),
                     tuple(fitted["eval_ps"]), tuple(fitted["widths_ps"]),
                     tuple((s["x_late_ps"], s["reset_late_ps"]) for s in fitted["stages"]))
        if signature in seen:
            raise ValueError("fit repeated a rejected schedule")
        seen.add(signature)
        if _screen(variant, folder, fitted, vectors, roles, attempt):
            return fitted
        trace = folder
    raise ValueError("calibration exhausted its fit budget")


def _verify(variant, folder, record, schedule, report, random_count, seed):
    """Use the qualification checks on newly generated decks, including stress."""
    record.update(schedule=schedule, leaf_measurements={}, stress={})
    qualification._schedule(record)
    folder.mkdir()
    write_json(folder / "schedule.json", schedule)
    report.update(schedule_sha256=digest(folder / "schedule.json"), period_ps=schedule["period_ps"])
    vectors = trial.stimuli()
    read_ps = None
    for role, source in qualification.ROLES.items():
        rows = vectors[source]
        burst, leaves = qualification._measure(variant, schedule, folder / role,
                                               [word for word, _ in rows], read_ps,
                                               measure_only=False)
        if role == "training":
            read_ps = burst["read_ps"]
            record["read_ps"] = report["read_ps"] = read_ps
        record[role] = burst
        record["leaf_measurements"][role] = leaves
        qualification._burst(record, role, burst, leaves, rows)
        if burst["verdict"] != "pass":
            break
    summary = qualification._summary(record)
    record.update(summary)
    report["qualification"] = summary
    write_json(folder / "results.json", record)
    if summary["verdict"] != "pass":
        return

    report["fresh_occupied_pj"] = record["fresh"]["occupied_pj"]
    report["energy_pass"] = report["fresh_occupied_pj"] <= report["energy_limit_pj"]
    streams = {"directed": stress.DIRECTED}
    if random_count:
        streams["random"] = stress.random_words(random_count, seed)
    for role, words in streams.items():
        burst, leaves = qualification._measure(variant, schedule, folder / "stress" / role,
                                               words, read_ps, measure_only=False, directed=True,
                                               seed=seed if role == "random" else None)
        qualification._burst(record, role, burst, leaves, [(w, check.dot4(w)) for w in words])
        record["stress"][role] = dict(burst, leaf_measurements=leaves)
        report["stress"][role] = dict(verdict=burst["verdict"], errors=burst["errors"])
        report["qualification"] = qualification._summary(record)
        record.update(report["qualification"])
        write_json(folder / "results.json", record)
    if report["energy_pass"] and all(b["verdict"] == "pass" for b in report["stress"].values()):
        report["verdict"] = "pass"


def run(source, out, *, schedule=None, trace=None, verify_only=False, period=None,
        eval_width=None, lead=None, fit_all=False, attempts=3, area_limit=AREA_LIMIT,
        energy_limit_pj=ENERGY_LIMIT_PJ, random_count=0, seed=0x5eed, liberty=None):
    """Keep the calibration history and separate timing, energy and stress verdicts."""
    if (type(attempts) is not int or attempts < 1 or type(random_count) is not int or random_count < 0
            or not all(isfinite(v) and v > 0 for v in (area_limit, energy_limit_pj))
            or period is not None and (type(period) is not int or period <= 0)):
        raise ValueError("invalid period or search limits")
    if trace is not None and schedule is not None:
        raise ValueError("choose a seed schedule or a prior trial")
    if verify_only and (trace is not None or fit_all or any(
            v is not None for v in (period, eval_width, lead))):
        raise ValueError("verification uses a frozen schedule without fit options")
    out = Path(out).resolve()
    out.mkdir(parents=True)
    report = dict(source=str(source), verify_only=verify_only, attempts=[], fit_budget=attempts,
                  trace=str(trace) if trace else None, schedule=str(schedule) if schedule else None,
                  target_ps=period, eval_width_ps=eval_width, lead_ps=lead, calibration_roles=[],
                  area_limit_um2=area_limit, energy_limit_pj=energy_limit_pj, random_count=random_count,
                  seed=seed if random_count else None, verdict="fail", stress={})
    try:
        variant, record, projected = _select(source)
        route = record["route"]
        report.update(variant=str(variant), route_sha256=route["sha256"],
                      cell_area_um2=route["cell_area_um2"], core_area_um2=route["core_area_um2"])
        report["area_pass"] = route["cell_area_um2"] <= area_limit
        if not report["area_pass"]:
            raise ValueError("routed cell area exceeds budget")
        if verify_only:
            frozen = window_fit._load(Path(schedule) if schedule else variant / "schedule.json")
        else:
            if schedule is None and trace is None and projected is not None:
                schedule = projected
                report["schedule"] = str(projected)
            frozen = _tune(variant, out, record, report, schedule=schedule, trace=trace,
                           period=period, eval_width=eval_width, lead=lead, fit_all=fit_all,
                           attempts=attempts, liberty=liberty)
        report["reused_roles"] = sorted(set(report.get("reused_roles", report["calibration_roles"])) |
                                        frozen.get("calibration", {}).get("traces", {}).keys())
        _verify(variant, out / "verified", record, frozen, report, random_count, seed)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError, CalledProcessError) as error:
        report["error"] = str(error)
    finally:
        write_json(out / "autotune.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="closure.json or a routed dot variant")
    parser.add_argument("out", type=Path, help="fresh run directory")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--schedule", type=Path, help="seed or frozen schedule JSON")
    inputs.add_argument("--trace", type=Path, help="prior TT 5 ps trial on this route")
    parser.add_argument("--verify-only", action="store_true", help="replay a saved schedule directly")
    parser.add_argument("--liberty", type=Path, help="TT timing library for an initial OpenSTA plan")
    parser.add_argument("--fit-all", action="store_true", help="reuse fresh and challenge in calibration")
    parser.add_argument("--attempts", type=int, default=3, help="maximum fitted schedules after the seed")
    parser.add_argument("--period", type=int, help="exact target in ps, default is projected minimum plus reserve")
    width = parser.add_mutually_exclusive_group()
    width.add_argument("--eval-width", type=int, help="E high time in ps")
    width.add_argument("--optimize-width", dest="eval_width", action="store_const", const="auto")
    lead = parser.add_mutually_exclusive_group()
    lead.add_argument("--lead", type=int, nargs="+", help="FAST lead in ps, shared or one per bank")
    lead.add_argument("--optimize-lead", dest="lead", action="store_const", const="auto")
    parser.add_argument("--area-limit", type=float, default=AREA_LIMIT, help="maximum cell area in µm²")
    parser.add_argument("--energy-limit-pj", type=float, default=ENERGY_LIMIT_PJ,
                        help="maximum occupied energy per fresh word in pJ")
    parser.add_argument("--random", dest="random_count", type=int, default=0,
                        help="additional random stress word count")
    parser.add_argument("--seed", type=lambda s: int(s, 0), default=0x5eed)
    args = parser.parse_args()
    if isinstance(args.lead, list) and len(args.lead) == 1:
        args.lead = args.lead[0]
    try:
        report = run(**vars(args))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(report["verdict"], report.get("error", ""), args.out / "autotune.json")
    return int(report["verdict"] != "pass")


if __name__ == "__main__":
    raise SystemExit(main())
