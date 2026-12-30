"""Estimate pulse schedules from routed dot traces and paired OpenSTA changes.

Setup and hold include the data guard. The first bank uses the launch and
next launch as references. Later banks use the previous E rise and FAST
fall. A projected schedule needs a new transient and a fixed-read replay.
"""

import argparse
from collections import defaultdict
import json
from math import ceil, floor, isfinite
from pathlib import Path

from surfing.compile.emit import vectors
from surfing.compile_dot.fast_dot import CARRY, FRESH, TRAIN
from surfing.tile.trace import edges, payload_sha256, read_raw

from . import check, fit_banks, pulse_check


ROLES = (("training", CARRY), ("fresh", FRESH), ("challenge", TRAIN))
GUARD_PS = 30
APERTURE_PS = 20


def _measure(meta, time, volts, read_ps, *, audit=None):
    """Collect physical offsets. Only a D guard miss or a nominal reset
    deadline past the next opening can be repaired from this trace.
    """
    if meta["guard_ps"] != GUARD_PS:
        raise ValueError("expected a 30 ps data guard")
    if audit is None:
        audit = pulse_check.audit(meta, time, volts, read_ps)
    if (set(audit["errors"]) - {"d", "window"}
            or audit["observed_words"] != audit["expected_words"]):
        raise ValueError(f"unusable pulse trace: {audit['errors']}")

    def fail(*args):
        raise ValueError(f"invalid clock pulse: {args}")

    launches, period, supply = (meta[k] for k in ("launches_ps", "period_ps", "supply_v"))
    banks = []
    for i, (stage, report) in enumerate(zip(meta["stages"], audit["stages"], strict=True)):
        x, reset = report["max_x_delay_ps"], report["max_reset_delay_ps"]
        if x is None or reset is None:
            raise ValueError(f"bank {i} has no observed high pulse")
        clocks = pulse_check.clocks(stage, launches, period, time, volts, supply, fail)
        start, end = stage["eval_open_ps"], stage["close_ps"]
        lead, width = start - stage["open_ps"], stage["eval_close_ps"] - start
        previous = meta["stages"][i - 1] if i else None
        origin = previous["eval_open_ps"] if previous else 0
        release = previous["close_ps"] if previous else period
        rows, pins = defaultdict(list), {}
        for pulse in stage["pulses"]:
            name = pulse["name"]
            if name in pins:
                raise ValueError(f"duplicate relay {name}")
            fast, enable = clocks[pulse["fast"]], clocks[pulse["e"]]
            high = edges(time, volts[pulse["e"]], .9 * supply)
            rows["peak"].extend(high["peak_v"])
            rows["dwell"].extend(b - a for a, b in zip(
                high["rise_ps"], high["fall_ps"], strict=True))
            setup, hold = [], []
            for launch, bit, f, e in zip(launches, pulse["values"], fast, enable, strict=True):
                if not f[0] < e[0] < launch + start + stage["x_late_ps"] + GUARD_PS < f[2]:
                    raise ValueError(f"invalid evaluation window for {name} at {launch} ps")
                # If the guard failed, the midpoint must still be at the expected rail.
                mid = (e[1] + e[2]) / 2
                band = check.settled(time, volts[pulse["d"]], bit, mid, mid, supply)
                if band is None:
                    raise ValueError(f"no reliable D band for {name} at {launch} ps")
                left, right = band
                setup.append(left - e[0] + start - origin + GUARD_PS)
                hold.append(e[3] - right + release - start + GUARD_PS)
                rows["margin"].append(min(e[0] - left, right - e[3]))
                rows["lead"].append(e[1] - f[1])
                rows["opening"].append(e[0] - f[0])
                rows["trail"].append(e[2] - f[2] + end - start)
                rows["fall"].append(f[2] - launch - end)
                rows["fast_open"].append(f[0] - launch - stage["open_ps"])
                rows["fast_close"].append(f[3] - launch - end)
                rows["eval_open"].append(e[0] - launch - start)
                rows["eval_close"].append(e[3] - launch - start - width)
                rows["fast_width"].append(f[2] - f[1] - (end - stage["open_ps"]))
                rows["eval_width"].append(e[2] - e[1] - width)
            pins[name] = (round(max(setup), 3), round(max(hold), 3))
        # Keep local clock skew separate from the requested root spacing.
        banks.append(dict(
            relays=pins, advance_ps=lead, measured_d_margin_ps=min(rows["margin"]),
            measured_min_lead_ps=min(rows["lead"]), measured_min_e_peak_v=min(rows["peak"]),
            measured_min_e_high_90_ps=min(rows["dwell"]), measured_max_x_ps=x,
            measured_max_reset_ps=reset, lead_floor_ps=lead + max(
                APERTURE_PS - min(rows["lead"]), -min(rows["opening"])),
            trail_ps=max(rows["trail"]) + APERTURE_PS, fall_ps=min(rows["fall"]),
            last_fast_fall_ps=max(rows["fall"]), last_eval_open_ps=max(rows["eval_open"]),
            fast_opening_ps=min(rows["fast_open"]), fast_closing_ps=max(rows["fast_close"]),
            eval_opening_ps=min(rows["eval_open"]), eval_closing_ps=max(rows["eval_close"]),
            fast_width_delta_ps=min(rows["fast_width"]), eval_width_delta_ps=min(rows["eval_width"])))
    return banks, audit


def measure(meta, time, volts, *, read_ps=None):
    """Return one relay -> (setup, hold) mapping per bank, in ps."""
    banks, _ = _measure(meta, time, volts, read_ps)
    return [bank["relays"] for bank in banks]


def _merge(banks, observed):
    for bank, other in zip(banks, observed, strict=True):
        if bank["relays"].keys() != other["relays"].keys():
            raise ValueError("relay inventory changed between bursts")
        for name, pair in other["relays"].items():
            bank["relays"][name] = tuple(map(max, bank["relays"][name], pair))
        for key, value in other.items():
            if key in ("relays", "advance_ps"):
                continue
            if key.startswith("measured_max_") or key in (
                    "lead_floor_ps", "trail_ps", "fast_closing_ps", "eval_closing_ps",
                    "last_fast_fall_ps", "last_eval_open_ps"):
                bank[key] = max(bank[key], value)
            else:
                bank[key] = min(bank[key], value)


def _load(path):
    if "holdout" in path.parts or "holdout" in path.resolve().parts:
        raise ValueError("holdout is reserved for replay")
    return json.loads(path.read_text())


def _collect(trial, stress, training_only):
    trial = Path(trial)
    schedule = _load(trial / "schedule.json")
    banks = read_ps = None
    traces = {}
    if training_only and stress:
        raise ValueError("training_only cannot include a directed burst")
    roles = ROLES[:1] if training_only else ROLES
    bursts = [(role, trial / role, [word for word, _ in vectors(stimulus)])
              for role, stimulus in roles]
    if stress:
        from .stress import DIRECTED

        # Only the named diagnostic sequence is eligible. Keep random
        # seeds and any independent holdout outside the calibration set.
        paths = [stress] if isinstance(stress, (str, Path)) else list(stress)
        if len(paths) != 1:
            raise ValueError("expected one explicit directed burst")
        bursts.append(("directed", Path(paths[0]), list(DIRECTED)))
    for role, folder, words in bursts:
        if role in ("fresh", "challenge") and not folder.exists() and not folder.is_symlink():
            continue
        meta = _load(folder / "meta.json")
        raw = folder / "trace.raw"
        if "holdout" in raw.resolve().parts:
            raise ValueError("holdout is reserved for replay")
        if (meta["words"] != words or meta["launches_ps"] != [
                meta["period_ps"] * i for i in range(1, len(words) + 1)]):
            raise ValueError(f"unexpected {role} stimulus")
        fit_banks._validate_schedule(meta)
        if meta["schedule"] != schedule or not meta["route_sha256"]:
            raise ValueError(f"missing route hashes or schedule mismatch in {role}")
        keys = ("route_sha256", "corner", "step_ps", "supply_v")
        if role == "training":
            source = {key: meta[key] for key in keys}
        elif any(meta[key] != source[key] for key in keys):
            raise ValueError(f"route or simulation mismatch in {role}")
        observed, audit = _measure(meta, *read_raw(raw, meta["stop_ps"]), read_ps)
        read_ps = audit["read_ps"]
        samples = payload_sha256(raw)
        if role == "directed" or (folder / "results.json").exists():
            report = _load(folder / "results.json")
            if (report["samples_sha256"] != samples or report["read_ps"] != read_ps
                    or report["errors"] != audit["errors"] or "seed" in report
                    or report["fixed_read"] != (role != "training")):
                raise ValueError(f"measurement mismatch in {role}")
        traces[role] = dict(samples_sha256=samples, words=len(words), errors=audit["errors"],
                            d_margins_ps=[round(b["measured_d_margin_ps"], 3) for b in observed])
        if banks is None:
            banks = observed
        else:
            _merge(banks, observed)
    source.update(source=trial.name, traces=traces, source_period_ps=schedule["period_ps"],
                  source_eval_width_ps=schedule["eval_width_ps"], source_read_ps=read_ps,
                  source_leads_ps=[b["advance_ps"] for b in banks])
    return banks, source


def inputs(trial, *, stress=(), training_only=False):
    """Merge the per-relay bounds from carry, fresh and available challenge traces."""
    banks, _ = _collect(trial, stress, training_only)
    return [bank["relays"] for bank in banks]


def _solve(banks, source, target_ps, eval_width_ps, lead_ps, reserve_ps):
    if type(reserve_ps) is not int or reserve_ps < 0 or (target_ps is not None and reserve_ps):
        raise ValueError("reserve_ps adds nonnegative spacing only to the fitted minimum")
    old_width, step = source["source_eval_width_ps"], source["step_ps"]
    # A short E pulse loses time at both edges. Screen for at least one
    # step of high rail after charging twice the shortening against dwell.
    # Check the actual peak on the new transient.
    dwell = min(b["measured_min_e_high_90_ps"] for b in banks)
    floor_ps = max(41, old_width - floor(max(0, dwell - step) / 2))
    width = floor_ps if eval_width_ps == "auto" else eval_width_ps
    if width is None:
        width = old_width
    if type(width) is not int or width <= 40:
        raise ValueError("E width must be an integer above 40 ps")
    if width < floor_ps:
        raise ValueError(f"E width {width} ps below projected floor {floor_ps} ps")
    if lead_ps is None or lead_ps == "auto":
        leads = []
        for bank in banks:
            lead = bank["advance_ps"]
            if lead_ps == "auto" or lead <= bank["lead_floor_ps"]:
                lead = max(1, ceil(bank["lead_floor_ps"] + GUARD_PS - APERTURE_PS))
            leads.append(lead)
    else:
        leads = [lead_ps] * len(banks) if type(lead_ps) is int else lead_ps
    if not isinstance(leads, (tuple, list)) or len(leads) != len(banks):
        raise ValueError("expected one FAST lead per bank")
    limits = []
    eval_low = width + 40
    earliest = 0
    for i, (b, lead) in enumerate(zip(banks, leads, strict=True)):
        if type(lead) is not int or lead <= max(0, b["lead_floor_ps"]):
            raise ValueError(f"insufficient FAST lead in bank {i}")
        if min(b["fast_width_delta_ps"], b["eval_width_delta_ps"]) < -APERTURE_PS:
            raise ValueError(f"insufficient leaf width in bank {i}")
        change = width - old_width
        pins = {name: [round(setup, 3), round(hold + change, 3)]
                for name, (setup, hold) in b["relays"].items()}
        # Each E rise must be late enough to keep its FAST phase nonnegative.
        setup = max(max(pair[0] for pair in pins.values()), 0, lead - earliest)
        earliest += setup
        hold = max(pair[1] for pair in pins.values())
        # A changed pulse can move X and its reset, even at fixed load.
        reserve = step if change or lead != source["source_leads_ps"][i] else 0
        x = step * ceil((b.get("x_estimate_ps", b["measured_max_x_ps"]) + reserve) / step)
        reset = step * ceil((b.get("reset_estimate_ps", b["measured_max_reset_ps"]) + reserve) / step)
        x = max(1, x, floor(b["last_eval_open_ps"] - GUARD_PS) + 1)
        reset = max(1, reset, floor(b["last_fast_fall_ps"] - GUARD_PS) + 1)
        read = 2 * check.READ_GUARD_PS if i == len(banks) - 1 else 0
        tail = max(width, b["trail_ps"] + change, x + GUARD_PS + read - b["fall_ps"])
        recovery = lead + max(40, max(reset, b["fast_closing_ps"]) + GUARD_PS - b["fast_opening_ps"])
        eval_low = max(eval_low, width + GUARD_PS + b["eval_closing_ps"] - b["eval_opening_ps"])
        stage = dict(b, relays=pins, advance_ps=lead, min_eval_ps=width - APERTURE_PS,
                     x_late_ps=x, reset_late_ps=reset, min_tail_ps=tail, recovery_ps=recovery)
        limits.append(fit_banks.Bank(setup, hold, tail, recovery, lead, stage))
    minimum = max(fit_banks._limits(limits, width, .001)[0], floor(eval_low) + 1)
    period = minimum + reserve_ps if target_ps is None else target_ps
    if type(period) is not int or period < minimum:
        raise ValueError(f"period {period} ps below minimum {minimum} ps")
    plan, margins = fit_banks.solve(limits, width, period)
    plan["min_period_ps"] = minimum
    margins["eval_recovery"] = round(plan["period_ps"] - eval_low, 3)
    for i, stage in enumerate(plan["stages"]):
        margins[f"bank{i}_lead"] = round(stage["advance_ps"] - stage["lead_floor_ps"], 3)
        for key, value in stage.items():
            if type(value) is float:
                stage[key] = round(value, 6 if key.endswith("_v") else 3)
    plan["guard_ps"] = GUARD_PS
    plan["calibration"] = dict(source, projected=True, min_eval_width_ps=floor_ps,
                               projected_safety_ps=margins,
                               projected_min_margin_ps=min(margins.values()))
    return plan


def fit(trial, target_ps=None, *, eval_width_ps=None, lead_ps=None, stress=(),
        training_only=False, reserve_ps=0):
    """Estimate a new schedule from one trial, preserving width and leads by default.

    Use eval_width_ps="auto" for the shortest screened width. Use
    lead_ps="auto" to target 30 ps at the measured leaves. An integer or
    per-bank list sets the leads directly. Pass stress=path to include
    the fixed-read directed diagnostic burst as calibration data. Use
    training_only=True to restrict calibration to the eight carry words.
    Without a target period, reserve_ps adds spacing to the estimated minimum.
    """
    banks, source = _collect(trial, stress, training_only)
    source["method"] = "projected from routed traces"
    return _solve(banks, source, target_ps, eval_width_ps, lead_ps, reserve_ps)


def project(fitted, bounds, *, reference, target_ps=None, eval_width_ps=None, lead_ps=None,
            reserve_ps=0):
    """Transfer a trace fit through paired OpenSTA changes on matching relay banks.

    Both timing estimates must use identical delay and load assumptions.
    Only the source route has SPICE evidence. Recheck the new route with
    all bursts, including the E peak and the high and low output rails.
    By default retain the fitted leads, increasing any that miss their
    projected floor to target a 30 ps leaf lead.
    """
    source = dict(fitted["calibration"])
    if "route_sha256" not in source or "holdout" in source["traces"]:
        raise ValueError("expected a fit from measured traces")
    source["source_route_sha256"] = source.pop("route_sha256")
    source["method"] = "projected from paired OpenSTA differences and source traces"
    banks = []
    for i, (stage, old, new) in enumerate(zip(fitted["stages"], reference, bounds, strict=True)):
        a = {r["name"]: r for r in old["relays"]}
        b = {r["name"]: r for r in new["relays"]}
        if (a.keys() != stage["relays"].keys() or a.keys() != b.keys()
                or len(a) != len(old["relays"]) or len(b) != len(new["relays"])):
            raise ValueError(f"relay inventory changed in bank {i}")
        change = {name: {key: value - a[name][key] for key, value in row.items()
                         if key.endswith("_ps") and key != "slack_ps"}
                  for name, row in b.items()}
        if not all(isfinite(value) for row in change.values() for value in row.values()):
            raise ValueError(f"nonfinite timing in bank {i}")
        earliest = "reset_first_ps" if i else "first_ps"
        pins = {}
        for name, (setup, hold) in stage["relays"].items():
            d = change[name]
            # Undo the fitted width change before projecting a new width.
            hold += source["source_eval_width_ps"] - fitted["eval_width_ps"]
            pins[name] = (setup + d["settled_ps"] - d["eval_opening_ps"],
                          hold + d["eval_closing_ps"] - d[earliest])
        # Move limiting clock and relay offsets by the worst local change.
        bank = dict(stage, relays=pins)
        for key, timing, fn in (
                ("fall_ps", "fall_early_ps", min),
                ("last_fast_fall_ps", "fall_late_ps", max),
                ("last_eval_open_ps", "eval_opening_ps", max),
                ("fast_opening_ps", "fast_opening_ps", min),
                ("fast_closing_ps", "fast_closing_ps", max),
                ("eval_opening_ps", "eval_opening_ps", min),
                ("eval_closing_ps", "eval_closing_ps", max)):
            bank[key] += fn(d[timing] for d in change.values())
        bank["x_estimate_ps"] = stage["measured_max_x_ps"] + max(
            d["x_late_ps"] for d in change.values())
        bank["reset_estimate_ps"] = stage["measured_max_reset_ps"] + max(
            d["reset_late_ps"] for d in change.values())
        bank["lead_floor_ps"] += max(max(d["rise_late_ps"] - d["eval_early_ps"],
                                          d["fast_opening_ps"] - d["eval_opening_ps"])
                                     for d in change.values())
        bank["trail_ps"] += max(d["eval_fall_late_ps"] - d["fall_early_ps"]
                                 for d in change.values())
        bank["fast_width_delta_ps"] += min(d["fall_early_ps"] - d["rise_late_ps"]
                                             for d in change.values())
        bank["eval_width_delta_ps"] += min(d["eval_fall_early_ps"] - d["eval_late_ps"]
                                             for d in change.values())
        banks.append(bank)
    if eval_width_ps is None:
        eval_width_ps = fitted["eval_width_ps"]
    return _solve(banks, source, target_ps, eval_width_ps, lead_ps, reserve_ps)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--period", type=int)
    parser.add_argument("--reserve", type=int, default=0)
    parser.add_argument("--eval-width", type=int)
    parser.add_argument("--optimize-width", action="store_true")
    parser.add_argument("--directed", type=Path)
    parser.add_argument("--training-only", action="store_true")
    parser.add_argument("--lead", type=int, nargs="+")
    parser.add_argument("--optimize-lead", action="store_true")
    args = parser.parse_args()
    if args.lead and args.optimize_lead:
        parser.error("choose either --lead or --optimize-lead")
    if args.eval_width and args.optimize_width:
        parser.error("choose either --eval-width or --optimize-width")
    width = "auto" if args.optimize_width else args.eval_width
    lead = "auto" if args.optimize_lead else args.lead
    if args.lead and len(args.lead) == 1:
        lead = args.lead[0]
    print(json.dumps(fit(args.trial, args.period, eval_width_ps=width, lead_ps=lead,
                         stress=args.directed, training_only=args.training_only,
                         reserve_ps=args.reserve), indent=2))


if __name__ == "__main__":
    main()
