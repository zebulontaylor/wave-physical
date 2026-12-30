"""Fit routed FAST and E timing on generic calibration words, then freeze it.

Training sets the output read for every other burst at that schedule.
A failed fresh burst can supply a second timing trace. Holdout runs once,
only after both calibration bursts pass. Verification never refits.
"""

import json
from math import ceil, isfinite
from pathlib import Path
from subprocess import CalledProcessError
from typing import NamedTuple

from surfing.tile.trace import edges, payload_sha256, read_raw
from surfing.wires.report import digest

from . import check, generic_schedule, generic_transient, generic_vectors, window_fit
from .route import write_json


STEP_PS = 5
GUARD_PS = window_fit.GUARD_PS
CALIBRATION = ("training", "fresh")
FIT_LIMIT = 3
FAILURES = (ValueError, RuntimeError, KeyError, TypeError, OSError, CalledProcessError)


class _Trial(NamedTuple):
    folder: Path
    schedule: dict
    bursts: dict
    attempt: dict


def _read(path):
    return json.loads(path.read_text())


def _start(out):
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"expected a fresh output directory at {out}")
    return dict(passed=False, launches=0, bursts={}, attempts=[], calibration_roles=[])


def _validate(schedule, route):
    if schedule["guard_ps"] != GUARD_PS:
        raise ValueError(f"expected a {GUARD_PS} ps data guard")
    calibration = schedule.get("calibration")
    if calibration is not None and (
            calibration["route_sha256"] != route or calibration["step_ps"] != STEP_PS
            or calibration["corner"] != "tt" or calibration["supply_v"] != 1.8
            or "training" not in calibration["traces"]
            or not set(calibration["traces"]).issubset(CALIBRATION)):
        raise ValueError("foreign route, conditions or reserved words in calibration")
    for width, stage in zip(schedule["widths_ps"], schedule["stages"], strict=True):
        if (stage["min_leaf_ps"] < width - window_fit.APERTURE_PS or
                stage["min_eval_ps"] < schedule["eval_width_ps"] - window_fit.APERTURE_PS):
            raise ValueError("relaxed leaf width limit")


def _burst(out, candidate, interface, route, schedule, rows, read_ps):
    words, expected = zip(*rows, strict=True)
    result = generic_transient.run(out, candidate, schedule, list(words), interface=interface,
                                   corner="tt", step_ps=STEP_PS, read_ps=read_ps)
    if (result["route_sha256"] != route or result["corner"] != "tt"
            or result["step_ps"] != STEP_PS or result["supply_v"] != 1.8
            or result["guard_ps"] != GUARD_PS or result["read_guard_ps"] != check.READ_GUARD_PS
            or result["period_ps"] != schedule["period_ps"] or result["launches"] != len(words)
            or result["fixed_read"] is not (read_ps is not None)
            or read_ps is not None and result["read_ps"] != read_ps
            or result["input_words"] != list(words) or result["expected_words"] != list(expected)):
        raise ValueError(f"{out.name} route, conditions, read or expected outputs changed")
    passed = not result["errors"]
    if (result["passed"] is not passed or result["verdict"] != ("pass" if passed else "fail")
            or passed and (result["observed_words"] != list(expected)
                           or not isfinite(result["read_ps"]) or result["read_ps"] <= 0
                           or len(result["margin_ps"]) != 2
                           or not all(map(isfinite, result["margin_ps"]))
                           or min(result["margin_ps"]) < check.READ_GUARD_PS)):
        raise ValueError(f"inconsistent {out.name} verdict")
    return result


def _samples(folder, schedule, rows, result):
    """Read only the samples just audited for this role."""
    path = folder / "meta.json"
    raw = folder / "trace.raw"
    meta = _read(path)
    if (folder.name not in CALIBRATION or meta["schedule"] != schedule
            or meta["words"] != [word for word, _ in rows]
            or digest(path) != result["meta_sha256"]
            or payload_sha256(raw) != result["samples_sha256"]):
        raise RuntimeError(f"changed or reserved timing trace in {folder}")
    return meta, *read_raw(raw, meta["stop_ps"])


def _widen(trial, role, rows):
    """Charge measured half-supply shrinkage to E, even if it missed 90%."""
    result = trial.bursts[role]
    meta, time, volts = _samples(trial.folder / role, trial.schedule, rows, result)
    width = trial.schedule["eval_width_ps"]
    shortest = width
    for stage in meta["stages"]:
        for pulse in stage["pulses"]:
            wave = edges(time, volts[pulse["e"]], meta["supply_v"] / 2)
            if len(wave["rise_ps"]) != len(rows) or len(wave["fall_ps"]) != len(rows):
                # Without a complete half-supply pulse, restore the broad E.
                return max(width + GUARD_PS, trial.schedule["calibration"]["source_eval_width_ps"])
            shortest = min(shortest, *(fall - rise for rise, fall in zip(
                wave["rise_ps"], wave["fall_ps"], strict=True)))
    trial.attempt["shortest_e_leaf_ps"] = round(shortest, 3)
    deficit = width - window_fit.APERTURE_PS - shortest
    return width + max(2 * STEP_PS, ceil(deficit) + STEP_PS)


def _measure(folder, schedule, rows, result):
    meta, time, volts = _samples(folder, schedule, rows, result)
    # A constant low bank supplies no X rise or reset edge in this burst.
    # Retain its existing deadlines rather than inferring zero delay.
    stages = []
    for stage, bounds in zip(result["stages"], schedule["stages"], strict=True):
        stage = stage.copy()
        for key in ("x", "reset"):
            delay = f"max_{key}_delay_ps"
            if stage[delay] is None:
                stage[delay] = bounds[f"{key}_late_ps"]
        stages.append(stage)
    return window_fit._measure(meta, time, volts, result["read_ps"],
                               audit=dict(result, stages=stages))[0]


def _fit(trial, vectors, target, reserve, *, width=None, extra_recovery=0):
    """Merge simultaneous guard, aperture and recovery constraints across banks."""
    folder, schedule, bursts, attempt = trial
    traces = {}
    banks = None
    for role, result in bursts.items():
        if role not in CALIBRATION:
            raise ValueError(f"cannot fit on {role}")
        if set(result["errors"]) - {"d", "window"}:
            raise ValueError(f"cannot project {role} pulse errors {result['errors']}")
        observed = _measure(folder / role, schedule, vectors[role], result)
        if banks is None:
            banks = observed
        else:
            window_fit._merge(banks, observed)
        traces[role] = dict(samples_sha256=result["samples_sha256"], words=result["launches"],
                            errors=result["errors"])
    training = bursts["training"]
    source = dict(method="routed relay windows", source=folder.name, traces=traces,
                  source_period_ps=schedule["period_ps"], source_read_ps=training["read_ps"],
                  source_eval_width_ps=schedule["eval_width_ps"],
                  source_leads_ps=[bank["advance_ps"] for bank in banks],
                  step_ps=STEP_PS, corner="tt", supply_v=1.8, route_sha256=training["route_sha256"])
    # Recheck both edges with two sample intervals of reserve for changes
    # in load activity. Only shorten E from the broad static seed. A data
    # guard repair keeps the width already demonstrated at the leaves.
    for bank in banks:
        for key in ("x", "reset"):
            bank[f"{key}_estimate_ps"] = bank[f"measured_max_{key}_ps"] + 2 * STEP_PS + extra_recovery
    if width is None and "calibration" not in schedule:
        width = "auto"
    fitted = window_fit._solve(banks, source, None, width, "auto", reserve)
    minimum = attempt["projected_min_period_ps"] = fitted["min_period_ps"]
    if target is None:
        return fitted
    if target < minimum:
        raise RuntimeError(f"target {target} ps below projected minimum {minimum} ps")
    return window_fit._solve(banks, source, target, width, "auto", 0)


def _retry_seed(seed):
    """Allow a wider E pulse and more FAST lead after an unusable initial pulse."""
    width = seed["eval_width_ps"] + GUARD_PS
    lead = max(stage["advance_ps"] for stage in seed["stages"]) + GUARD_PS
    options = dict(eval_width_ps=width, advance_ps=lead, guard_ps=GUARD_PS)
    bounds = seed["stages"]
    minimum = generic_schedule.choose(bounds, **options)["period_ps"]
    period = max(minimum, seed["period_ps"]) + 2 * GUARD_PS
    return generic_schedule.choose(bounds, period, **options)


def _freeze(out, report, folder, schedule, bursts, read_ps):
    _validate(schedule, report["route_sha256"])
    write_json(out / "schedule.json", schedule)
    report.update(folder=folder.name if folder != out else ".", schedule=schedule,
                  schedule_sha256=digest(out / "schedule.json"), period_ps=schedule["period_ps"],
                  bursts=bursts, launches=sum(b["launches"] for b in bursts.values()),
                  fresh_occupied_pj=bursts.get("fresh", {}).get("occupied_pj"), read_ps=read_ps)
    write_json(out / "summary.json", report)


def _replay(out, candidate, interface, report, vectors):
    folder = out / report["folder"]
    for role, rows in vectors.items():
        result = _burst(folder / role, candidate, interface, report["route_sha256"],
                        report["schedule"], rows, report["read_ps"])
        report["bursts"][role] = result
        report["launches"] += result["launches"]
        if role == "fresh":
            report["fresh_occupied_pj"] = result["occupied_pj"]
        if not result["passed"]:
            raise ValueError(f"fixed-read {role} failed: {result['errors']}")
        write_json(out / "summary.json", report)
    report["passed"] = True


def verify(out, candidate, *, interface, schedule, bursts, read_ps):
    """Replay named (input, expected) bursts at a previously frozen read delay."""
    out, candidate = Path(out), Path(candidate)
    report = _start(out)
    try:
        if not isfinite(read_ps) or read_ps <= 0 or not bursts:
            raise ValueError("expected a fixed read and at least one burst")
        design = _read(candidate / "design.json")
        vectors = {}
        for role, rows in bursts.items():
            if not role.isidentifier() or not rows:
                raise ValueError("expected named, nonempty verification bursts")
            vectors[role] = generic_vectors.verify(design, rows)
        report["route_sha256"] = _read(candidate / "route/summary.json")["sha256"]
        _freeze(out, report, out, schedule, {}, read_ps)
        _replay(out, candidate, interface, report, vectors)
    except FAILURES as error:
        report["error"] = str(error)
    write_json(out / "summary.json", report)
    return report


def _search(out, candidate, interface, report, vectors, target):
    path = candidate / "schedule.json"
    seed = _read(path)
    if "calibration" in seed:
        raise ValueError("expected a static seed from the routed timing planner")
    report["static_period_ps"] = seed["period_ps"]
    route = report["route_sha256"]
    if (candidate / "physical.json").exists():
        physical = _read(candidate / "physical.json")
        if (physical["route_sha256"] != route or physical["schedule"] != seed
                or physical["schedule_sha256"] != digest(path)):
            raise ValueError("static schedule or route changed after physical ranking")
    seen = set()

    def screen(name, plan):
        _validate(plan, route)
        folder = out / name
        folder.mkdir()
        write_json(folder / "schedule.json", plan)
        attempt = dict(folder=name, period_ps=plan["period_ps"], eval_width_ps=plan["eval_width_ps"],
                       schedule_sha256=digest(folder / "schedule.json"), bursts={})
        report["attempts"].append(attempt)
        return _Trial(folder, plan, {}, attempt)

    def simulate(trial, role):
        folder, plan, bursts, attempt = trial
        read = None if role == "training" else bursts["training"]["read_ps"]
        result = _burst(folder / role, candidate, interface, route, plan, vectors[role], read)
        bursts[role] = result
        attempt["bursts"][role] = {k: result[k] for k in (
            "passed", "errors", "read_ps", "samples_sha256", "launches")}
        write_json(out / "summary.json", report)
        return result["passed"]

    def project(trial, reserve, **options):
        for role in trial.bursts:
            if role not in report["calibration_roles"]:
                report["calibration_roles"].append(role)
        try:
            return _fit(trial, vectors, target, reserve, **options)
        except ValueError as error:
            trial.attempt["projection_error"] = str(error)

    # First measure one short burst. The static schedule stays available if
    # compression fails on paths that the training burst did not exercise.
    base = screen("seed", seed)
    simulate(base, "training")
    fit = project(base, 2 * GUARD_PS)
    if fit is None and not base.bursts["training"]["passed"]:
        base = screen("retry", _retry_seed(seed))
        simulate(base, "training")
        fit = project(base, 2 * GUARD_PS)
    source = base
    for index in range(1, FIT_LIMIT + 1):
        if fit is None:
            break
        signature = (fit["period_ps"], fit["eval_width_ps"], tuple(fit["eval_ps"]),
                     tuple(fit["phases_ps"]), tuple(fit["widths_ps"]),
                     tuple((s["x_late_ps"], s["reset_late_ps"]) for s in fit["stages"]))
        if signature in seen:
            break
        seen.add(signature)
        trial = screen(f"fit{index}", fit)
        if simulate(trial, "training") and simulate(trial, "fresh"):
            return trial
        if index == FIT_LIMIT:
            break
        reserve = (index + 2) * GUARD_PS
        role = next(reversed(trial.bursts))
        errors = trial.bursts[role]["errors"]
        if "e" in errors or "reset" in errors:
            # A failed pulse is not a trustworthy D window. Refit the last
            # usable traces with the additional width or recovery time.
            width = _widen(trial, role, vectors[role]) if "e" in errors else fit["eval_width_ps"]
            extra = GUARD_PS if "reset" in errors else 0
            trial.attempt.update(retry_eval_width_ps=width, extra_recovery_ps=extra)
            fit = project(source, reserve, width=width, extra_recovery=extra)
            continue
        fit = project(trial, reserve)
        source = trial
        if fit is None and base.bursts["training"]["read_ps"] and "fresh" not in base.bursts:
            # A missing pulse has no reliable midpoint for a guard repair.
            # Remeasure the additional inputs under the wider seed instead.
            simulate(base, "fresh")
            source = base
            fit = project(source, reserve, width=trial.schedule["eval_width_ps"])

    if target in (None, base.schedule["period_ps"]) and base.bursts["training"]["passed"]:
        if "fresh" not in base.bursts:
            simulate(base, "fresh")
        if base.bursts["fresh"]["passed"]:
            return base
    reason = next((a["projection_error"] for a in reversed(report["attempts"])
                   if "projection_error" in a), "no passing fit")
    raise ValueError(f"calibration rejected: {reason}")


def run(out, candidate, *, interface, period_ps=None):
    """Fit a route at TT. A requested period is exact, including during qualification."""
    out, candidate = Path(out), Path(candidate)
    report = _start(out)
    report["target_ps"] = period_ps
    try:
        if period_ps is not None and (type(period_ps) is not int or period_ps <= 0):
            raise ValueError("expected a positive integer period in ps")
        report["route_sha256"] = _read(candidate / "route/summary.json")["sha256"]
        vectors = generic_vectors.bursts(_read(candidate / "design.json"))
        if not all(vectors[role] for role in (*CALIBRATION, "holdout")):
            raise ValueError("expected training, fresh and holdout vectors")
        folder, schedule, bursts, _ = _search(out, candidate, interface, report,
                                              {k: vectors[k] for k in CALIBRATION}, period_ps)
        seen = {word for role in CALIBRATION for word, _ in vectors[role]}
        report["holdout_overlap_words"] = sorted(seen.intersection(w for w, _ in vectors["holdout"]))
        _freeze(out, report, folder, schedule, bursts, bursts["training"]["read_ps"])
        _replay(out, candidate, interface, report, {"holdout": vectors["holdout"]})
    except FAILURES as error:
        report["error"] = str(error)
    write_json(out / "summary.json", report)
    return report
