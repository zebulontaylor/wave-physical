"""Fit integer-ps FAST and E offsets from routed dot4 traces."""

import argparse
from dataclasses import dataclass
import json
from math import ceil
from pathlib import Path

from surfing.compile.emit import vectors
from surfing.compile_dot.fast_dot import CARRY, FRESH, TRAIN
from surfing.tile.trace import payload_sha256, read_raw

from . import check, pulse_check


@dataclass
class Bank:
    """Setup and hold bound the E spacing. Tail measures E rise to FAST fall."""

    setup: float
    hold: float
    min_tail: float
    recovery: float
    lead: int
    stage: dict


def measure(meta, time, volts, *, first_inputs=None):
    """Project the observed data windows onto the preceding bank's root edges."""
    banks, audit = _measure(meta, time, volts, first_inputs=first_inputs)
    return banks, audit["errors"]


def _measure(meta, time, volts, *, first_inputs=None, repair=False, read_ps=None,
             audit_fn=None):
    if audit_fn is None:
        audit_fn = pulse_check.audit
    audit = audit_fn(meta, time, volts, read_ps)
    errors = audit["errors"]
    allowed = {"d"} if repair else {"window"}
    if set(errors) - allowed or audit["observed_words"] != audit["expected_words"]:
        raise ValueError(f"training burst has errors: {errors}")

    def fail(*args):
        raise ValueError(f"invalid clock pulse: {args}")

    period, guard, step = (meta[k] for k in ("period_ps", "guard_ps", "step_ps"))
    launches, supply = meta["launches_ps"], meta["supply_v"]
    banks = []
    for i, stage in enumerate(meta["stages"]):
        summary = audit["stages"][i]
        x, reset = summary["max_x_delay_ps"], summary["max_reset_delay_ps"]
        if x is None or reset is None:
            raise ValueError(f"bank {i} has no observed high pulse")
        x_late, reset_late = (step * ceil(delay / step) for delay in (x, reset))
        lead = stage["eval_open_ps"] - stage["open_ps"]
        gates = pulse_check.clocks(stage, launches, period, time, volts, supply, fail)
        previous = meta["stages"][i - 1] if i else None
        # The first cone starts at launch and ends at the next launch. Later
        # cones see the previous E rise and the previous FAST fall.
        start = previous["eval_open_ps"] if previous else 0
        end = previous["close_ps"] if previous else period
        setup, hold, lead_times, trails, falls, openings = [], [], [], [], [], []
        d_margin = float("inf")
        for pulse in stage["pulses"]:
            fast, enable = gates[pulse["fast"]], gates[pulse["e"]]
            begin = len(setup)
            for launch, bit, f, e in zip(launches, pulse["values"], fast, enable, strict=True):
                if e[2] - e[1] <= stage["min_eval_ps"]:
                    raise ValueError(f"insufficient evaluation width in bank {i}")
                data = volts[pulse["d"]]
                band = check.settled(time, data, bit, e[0] - guard, e[3] + guard, supply)
                if band is None and repair:
                    # Only project a guard miss from the expected rail at mid-E.
                    midpoint = (e[1] + e[2]) / 2
                    band = check.settled(time, data, bit, midpoint, midpoint, supply)
                if band is None:
                    raise ValueError(f"no reliable D band for {pulse['d']} at launch {launch}")
                left, right = band
                d_margin = min(d_margin, e[0] - left, right - e[3])
                setup.append(left - e[0] + stage["eval_open_ps"] - start + guard)
                hold.append(e[3] - right + end - stage["eval_open_ps"] + guard)
                lead_times.append(e[1] - f[1])
                trails.append(e[2] - f[2] + stage["close_ps"] - stage["eval_open_ps"])
                falls.append(f[2] - launch - stage["close_ps"])
                openings.append(f[0] - launch - stage["open_ps"])
                # Only a nominal reset deadline can overlap the next pulse.
                valid = launch + stage["eval_open_ps"] + stage["x_late_ps"] + guard
                deadline = launch + stage["close_ps"] + stage["reset_late_ps"] + guard
                if not f[0] < e[0] < valid < f[2] < deadline:
                    raise ValueError(f"invalid evaluation window in bank {i}")
            if i == 0 and first_inputs is not None:
                first_inputs[pulse["name"]] = (max(setup[begin:]), max(hold[begin:]))
        if lead <= 0 or min(lead_times) <= 20:
            raise ValueError(f"insufficient FAST lead in bank {i}")
        read = 2 * check.READ_GUARD_PS if i == len(meta["stages"]) - 1 else 0
        min_tail = max(40 - lead, max(trails) + 20, x_late + guard + read - min(falls))
        recovery = lead + max(40, reset_late + guard - min(openings))
        bounds = dict(min_eval_ps=stage["min_eval_ps"], advance_ps=lead,
                      x_late_ps=x_late, reset_late_ps=reset_late,
                      measured_min_lead_ps=round(min(lead_times), 3),
                      measured_max_x_ps=x, measured_max_reset_ps=reset,
                      measured_d_margin_ps=round(d_margin, 3))
        banks.append(Bank(max(max(setup), lead if not i else 0), max(hold),
                          min_tail, recovery, lead, bounds))
    return banks, audit


def _limits(banks, eval_width, slack):
    """Round each edge separately so that every constraint retains slack."""
    def reserve(value):
        return ceil(round(value + slack, 6))

    setup = [reserve(b.setup) for b in banks]
    hold = [reserve(b.hold) for b in banks]
    recovery = [reserve(b.recovery) for b in banks]
    tails = [reserve(b.min_tail) for b in banks]
    for i in range(1, len(banks)):
        tails[i - 1] = max(tails[i - 1], setup[i] + hold[i])
    minimum = max(reserve(eval_width + 40), setup[0] + hold[0],
                  max(t + r for t, r in zip(tails, recovery, strict=True)))
    return minimum, setup, hold, tails, recovery


def solve(banks, eval_width, target_ps=None):
    """Maximize minimum slack, then center each independent interval.

    An E spacing must exceed setup and leave hold time before the preceding
    FAST fall. The fall must also leave recovery time before the next word.
    """
    minimum = _limits(banks, eval_width, .001)[0]
    period = minimum if target_ps is None else target_ps
    if type(period) is not int or period < minimum:
        raise ValueError(f"period {period} ps below minimum {minimum} ps")

    # Search at the timing report's 0.001 ps precision. The actual offsets
    # stay on the integer ps grid required by the root sources.
    low, high = 1, period * 1000
    while low + 1 < high:
        mid = (low + high) // 2
        if _limits(banks, eval_width, mid / 1000)[0] <= period:
            low = mid
        else:
            high = mid
    _, setup, hold, tails, recovery = _limits(banks, eval_width, low / 1000)
    first = banks[0]
    evaluations = [(setup[0] + period - hold[0]) // 2]
    margins = dict(eval_recovery=period - eval_width - 40,
                   bank0_setup=evaluations[0] - first.setup,
                   bank0_hold=period - first.hold - evaluations[0])
    widths, stages = [], []
    for i, bank in enumerate(banks):
        high = period - bank.recovery
        tail = (tails[i] + period - recovery[i]) // 2
        if i + 1 < len(banks):
            following = banks[i + 1]
            delta = (setup[i + 1] + tail - hold[i + 1]) // 2
            evaluations.append(evaluations[-1] + delta)
            margins[f"bank{i+1}_setup"] = delta - following.setup
            margins[f"bank{i+1}_hold"] = tail - delta - following.hold
        margins[f"bank{i}_tail"] = tail - bank.min_tail
        margins[f"bank{i}_reset"] = high - tail
        width = tail + bank.lead
        widths.append(width)
        stages.append(dict(bank.stage, min_leaf_ps=width - 20))
    if min(margins.values()) <= 0:
        raise ValueError("no positive training margin at this period")
    phases = [e - b.lead for e, b in zip(evaluations, banks, strict=True)]
    plan = dict(period_ps=period, min_period_ps=minimum, eval_width_ps=eval_width,
                phases_ps=phases, eval_ps=evaluations, widths_ps=widths, stages=stages)
    return plan, {key: round(value, 3) for key, value in margins.items()}


def _validate_schedule(meta):
    source = meta["schedule"]
    if (source["period_ps"] != meta["period_ps"] or source["guard_ps"] != meta["guard_ps"]
            or not 40 < source["eval_width_ps"] < meta["period_ps"] - 40
            or not 0 < meta["step_ps"] <= 10):
        raise ValueError("inconsistent training schedule")
    for stage, bounds, phase, width, start in zip(
            meta["stages"], source["stages"], source["phases_ps"],
            source["widths_ps"], source["eval_ps"], strict=True):
        if (stage["open_ps"] != phase or stage["close_ps"] != phase + width
                or stage["eval_open_ps"] != start
                or stage["eval_close_ps"] != start + source["eval_width_ps"]
                or any(stage[k] != bounds[k] for k in
                       ("min_leaf_ps", "min_eval_ps", "x_late_ps", "reset_late_ps"))):
            raise ValueError("inconsistent training bank")


def fit(folder, target_ps=None, *, first_inputs=None):
    """Return a replay schedule. The prediction needs a new transient to qualify."""
    folder = Path(folder)
    if folder.name != "training":
        raise ValueError("expected a training directory")
    meta = json.loads((folder / "meta.json").read_text())
    words = [word for word, _ in vectors(CARRY)]
    if len(words) != 8 or meta["words"] != words:
        raise ValueError("expected the eight carry training words in order")
    _validate_schedule(meta)
    source = meta["schedule"]
    raw = folder / "trace.raw"
    banks, errors = measure(meta, *read_raw(raw, meta["stop_ps"]), first_inputs=first_inputs)
    plan, margins = solve(banks, source["eval_width_ps"], target_ps)
    plan["guard_ps"] = source["guard_ps"]
    plan["calibration"] = dict(
        method="training trace only", source=f"{folder.parent.name}/training",
        samples_sha256=payload_sha256(raw), source_period_ps=meta["period_ps"],
        source_words=len(words), source_audit=errors, route_sha256=meta["route_sha256"],
        corner=meta["corner"], step_ps=meta["step_ps"], projected_safety_ps=margins)
    return plan


def _merge(a, b):
    bounds = dict(a.stage)
    for key in ("x_late_ps", "reset_late_ps", "measured_max_x_ps", "measured_max_reset_ps"):
        bounds[key] = max(a.stage[key], b.stage[key])
    for key in ("measured_min_lead_ps", "measured_d_margin_ps"):
        bounds[key] = min(a.stage[key], b.stage[key])
    return Bank(max(a.setup, b.setup), max(a.hold, b.hold), max(a.min_tail, b.min_tail),
                max(a.recovery, b.recovery), a.lead, bounds)


def fit_repair(trial: Path, target_ps=None):
    """Fit a shared schedule from carry, fresh and optional challenge traces.

    Reserve holdout for independent replay. The projected margins require a new
    transient at the proposed offsets.
    """
    trial = Path(trial)
    if "holdout" in trial.parts or "holdout" in (trial / "schedule.json").resolve().parts:
        raise ValueError("holdout is reserved for replay")
    schedule = json.loads((trial / "schedule.json").read_text())
    traces = {}
    banks = read_ps = None
    for role, path in (("training", CARRY), ("fresh", FRESH), ("challenge", TRAIN)):
        folder = trial / role
        if role == "challenge" and not folder.exists() and not folder.is_symlink():
            continue
        if any("holdout" in (folder / name).resolve().parts
               for name in ("meta.json", "trace.raw")):
            raise ValueError("holdout is reserved for replay")
        meta = json.loads((folder / "meta.json").read_text())
        words = [word for word, _ in vectors(path)]
        launches = [meta["period_ps"] * i for i in range(1, len(words) + 1)]
        if meta["words"] != words or meta["launches_ps"] != launches:
            raise ValueError(f"unexpected {role} stimulus")
        _validate_schedule(meta)
        if meta["schedule"] != schedule:
            raise ValueError(f"schedule mismatch in {role}")
        keys = ("route_sha256", "corner", "step_ps", "supply_v")
        if not meta["route_sha256"]:
            raise ValueError(f"missing route hashes in {role}")
        if role == "training":
            source = {key: meta[key] for key in keys}
        elif any(meta[key] != source[key] for key in keys):
            raise ValueError(f"route or simulation mismatch in {role}")
        raw = folder / "trace.raw"
        time, volts = read_raw(raw, meta["stop_ps"])
        observed, audit = _measure(meta, time, volts, repair=True, read_ps=read_ps)
        read_ps = audit["read_ps"]
        traces[role] = dict(samples_sha256=payload_sha256(raw), words=len(words),
                            errors=audit["errors"],
                            d_margins_ps=[b.stage["measured_d_margin_ps"] for b in observed])
        banks = observed if banks is None else [
            _merge(a, b) for a, b in zip(banks, observed, strict=True)]
    plan, margins = solve(banks, schedule["eval_width_ps"], target_ps)
    plan["guard_ps"] = schedule["guard_ps"]
    plan["calibration"] = dict(method="merged traces with midpoint D guard repair",
                               source=trial.name, traces=traces, **source,
                               source_period_ps=schedule["period_ps"],
                               projected_safety_ps=margins)
    return plan


def predict(folder):
    """Return the minimum integer period with positive projected margins."""
    return fit(folder)["min_period_ps"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training", type=Path)
    parser.add_argument("target_ps", type=int, nargs="?")
    args = parser.parse_args()
    print(json.dumps(fit(args.training, args.target_ps), indent=2))


if __name__ == "__main__":
    main()
