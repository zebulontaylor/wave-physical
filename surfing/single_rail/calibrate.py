"""Fit a two-bank FAST schedule to one routed training burst."""

import argparse
from collections import defaultdict
import json
from math import ceil
from pathlib import Path

from surfing.compile.emit import vectors
from surfing.compile_dot.fast_dot import CARRY
from surfing.tile.trace import payload_sha256, read_raw

from . import check, pulse_check


def measure(meta, time, volts):
    """Measure rail intervals relative to their launching edges."""
    launches = meta["launches_ps"]
    period = meta["period_ps"]
    supply = meta["supply_v"]
    guard = meta["guard_ps"]
    first, second = meta["stages"]
    audit = pulse_check.audit(meta, time, volts)
    # The nominal reset deadline can overrun the next FAST edge even
    # when the observed low interval begins well before that edge.
    if set(audit["errors"]) - {"window"} or audit["observed_words"] != audit["expected_words"]:
        raise ValueError(f"training burst has errors: {audit['errors']}")

    def fail(*args):
        raise ValueError(f"invalid clock pulse: {args}")

    measurements = []
    for index, bank in enumerate((first, second)):
        gates = pulse_check.clocks(bank, launches, period, time, volts, supply, fail)
        data = defaultdict(list)
        for pulse in bank["pulses"]:
            for i, (launch, bit) in enumerate(zip(launches, pulse["values"], strict=True)):
                fast = gates[pulse["fast"]][i]
                enable = gates[pulse["e"]][i]
                start = launch + bank["eval_open_ps"]
                end = launch + bank["close_ps"]
                data["lead"].append(enable[1] - fast[1])
                data["eval_high"].append(enable[2] - enable[1])
                data["fast_open"].append(fast[0] - launch - bank["open_ps"])
                data["fast_fall"].append(fast[2] - end)
                data["eval_open"].append(enable[0] - start)
                data["eval_end"].append(enable[3] - start)
                left, right = check.settled(time, volts[pulse["d"]], bit,
                                            enable[0] - guard, enable[3] + guard, supply)
                data["setup"].append(enable[0] - left)
                data["hold"].append(right - enable[3])
                # The first bank sees a new word at each launch. The second
                # sees evaluation from the first E and reset from its FAST fall.
                data["data_start"].append(left - launch - (first["eval_open_ps"] if index else 0))
                data["data_end"].append(right - launch - (first["close_ps"] if index else period))
        summary = audit["stages"][index]
        data["x"] = summary["max_x_delay_ps"]
        data["reset"] = summary["max_reset_delay_ps"]
        if data["x"] is None or data["reset"] is None:
            raise ValueError(f"bank {index} has no observed high pulse")
        measurements.append(data)
    return measurements, audit["errors"]


def fit(data, source, period, step):
    """Center E in each observed D window and reserve time for reset.

    The first E offset is independent of the inter-bank spacing. For the
    second bank, let delta be the spacing between E rises and tail be the
    time from the first E rise to the first FAST fall. The feasible region
    has delta >= delta_low, tail >= delta + hold and tail <= tail_high.
    Equal slack on all three constraints maximizes their minimum margin.
    """
    first, second = data
    guard = source["guard_ps"]
    lead, = set(e - f for e, f in zip(source["eval_ps"], source["phases_ps"], strict=True))
    reset = [step * ceil(bank["reset"] / step) for bank in data]
    first_low = max(first["data_start"]) - min(first["eval_open"]) + guard
    first_high = period + min(first["data_end"]) - max(first["eval_end"]) - guard
    delta_low = max(second["data_start"]) - min(second["eval_open"]) + guard
    hold = max(second["eval_end"]) - min(second["data_end"]) + guard
    tail_high = period - lead + min(first["fast_open"]) - reset[0] - guard
    slack = (tail_high - delta_low - hold) / 3
    start = round((first_low + first_high) / 2)
    delta = round(delta_low + slack)
    tail = round(tail_high - slack)
    margins = dict(first_setup=start - first_low, first_hold=first_high - start,
                   second_setup=delta - delta_low, second_hold=tail - delta - hold,
                   first_reset=tail_high - tail)
    if min(margins.values()) <= 0:
        raise ValueError("no positive training margin at this period")
    evaluations = [start, start + delta]
    widths = [tail + lead, source["widths_ps"][1]]
    stages = []
    for i, bank in enumerate(data):
        x_late = step * ceil(bank["x"] / step)
        min_eval = source["stages"][i]["min_eval_ps"]
        if (min(bank["lead"]) <= 20 or min(bank["eval_high"]) <= min_eval or
                not 40 < widths[i] < period - 40 or
                period - widths[i] + min(bank["fast_open"]) <= reset[i] + guard or
                widths[i] - lead + min(bank["fast_fall"]) <= x_late + guard):
            raise ValueError(f"insufficient pulse margin in bank {i}")
        stages.append(dict(min_eval_ps=min_eval, min_leaf_ps=widths[i] - 20,
                           x_late_ps=x_late, reset_late_ps=reset[i], advance_ps=lead,
                           measured_d_setup_ps=round(min(bank["setup"]), 3),
                           measured_d_hold_ps=round(min(bank["hold"]), 3),
                           measured_min_lead_ps=round(min(bank["lead"]), 3),
                           measured_max_x_ps=bank["x"], measured_max_reset_ps=bank["reset"]))
    plan = dict(period_ps=period, guard_ps=guard, eval_width_ps=source["eval_width_ps"],
                eval_ps=evaluations, phases_ps=[e - lead for e in evaluations],
                widths_ps=widths, stages=stages)
    return plan, {key: round(value, 3) for key, value in margins.items()}


def derive(folder: Path, period_ps: int) -> dict:
    """Use only the eight carry training words. Margins are empirical."""
    if folder.name != "training":
        raise ValueError("expected a training directory")
    meta = json.loads((folder / "meta.json").read_text())
    words = [word for word, _ in vectors(CARRY)]
    if len(words) != 8 or meta["words"] != words:
        raise ValueError("expected the eight carry training words in order")
    raw = folder / "trace.raw"
    data, errors = measure(meta, *read_raw(raw, meta["stop_ps"]))
    source = meta["schedule"]
    plan, margins = fit(data, source, period_ps, meta["step_ps"])
    plan["calibration"] = dict(
        method="training trace only", source=f"{folder.parent.name}/training",
        samples_sha256=payload_sha256(raw), source_period_ps=meta["period_ps"],
        source_words=len(meta["launches_ps"]), source_audit=errors,
        sta_min_period_ps=source["min_period_ps"], projected_safety_ps=margins)
    return plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("training", type=Path)
    parser.add_argument("period_ps", type=int)
    args = parser.parse_args()
    print(json.dumps(derive(args.training, args.period_ps), indent=2))


if __name__ == "__main__":
    main()
