"""Estimate a first TT schedule for a mapped single-rail kernel."""

from bisect import bisect_right
from functools import lru_cache
import json
from math import ceil, isfinite
import os
from pathlib import Path

from . import pulse_schedule
from .map import TT
from .route import OPENROAD


CAP_FF = (1.4, 1.4, 3.4)
# The isolated probe uses a 30 ps source ramp, or 18 ps from 20% to 80%.
PROBE_SLEW_PS = 18


@lru_cache(maxsize=1)
def _probe():
    path = Path(__file__).with_name("pulse_cell") / "probe.json"
    measurements = json.loads(path.read_text())["loads_ff"]
    fields = ("rise_ps", "reset_ps", "ready_ps", "low_ps", "rise_slew_ps", "fall_slew_ps")
    loads = sorted(int(load) for load in measurements)
    rows = []
    for load in loads:
        highs = [slot for slot in measurements[str(load)]["slots"] if "ready_ps" in slot]
        rows.append(tuple(max(slot[field] for slot in highs) for field in fields))
    return loads, rows


def relay_timing(x_load_ff):
    """Estimate rise, reset, ready, low and both 20–80% slews in ps.

    The probe measures X at 50% from the E rise and FAST fall. Ready and
    low use 90% and 10% respectively. Interpolate between measured loads
    and extend the nearest segment beyond them for the initial estimate.
    """
    if not isfinite(x_load_ff) or x_load_ff < 0:
        raise ValueError("expected a finite nonnegative X load in fF")
    loads, rows = _probe()
    left = min(len(loads) - 2, max(0, bisect_right(loads, x_load_ff) - 1))
    fraction = (x_load_ff - loads[left]) / (loads[left + 1] - loads[left])
    return tuple(a + fraction * (b - a) for a, b in zip(rows[left], rows[left + 1]))


def estimate(candidate, *, liberty=None, spef=None):
    """Time a kernel's mapped.v with ideal wires or an explicit SPEF.

    OpenSTA times the static paths from each control leaf with a zero-delay
    relay. Allow for the preceding bank's response at D and keep a common
    deadline for all X pins and output ports in each bank.
    """
    if liberty is None:
        liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")) / TT
    bounds = pulse_schedule.estimate(
        Path(candidate) / "design.json", liberty, spef, cap_ff=CAP_FF, profile=True,
        x_late_ps=0, reset_early_ps=0, reset_late_ps=0)
    previous_ready = previous_low = 0
    for bank in bounds:
        rows = bank["relays"]
        ready, low = [], []
        for row in rows:
            _, _, rise, fall, _, _ = relay_timing(row["x_load_ff"])
            # Reserve half the extra transition time for a slower leaf.
            rise += max(0, row["eval_rise_slew_ps"] - PROBE_SLEW_PS) / 2
            fall += max(0, row["fast_fall_slew_ps"] - PROBE_SLEW_PS) / 2
            row["x_late_ps"] += ceil(rise)
            row["reset_late_ps"] += ceil(fall)
            row["settled_ps"] += previous_ready
            row["reset_settled_ps"] += previous_low
            ready.append(rise)
            low.append(fall)
        for key in ("settled_ps", "reset_settled_ps", "x_late_ps", "reset_late_ps"):
            bank[key] = max(row[key] for row in rows)
        previous_ready, previous_low = ceil(max(ready)), ceil(max(low))
    return bounds


def choose(bounds, period_ps=None, *, eval_width_ps=None, guard_ps=30, advance_ps=50, reserve_ps=0):
    """Fit paired data and pulse windows, reserving a high rail on each leaf.

    The voltage estimate assumes linear ramps. It screens the initial plan
    for heavily loaded trees. The transient still checks every actual pulse.
    With no target period, reserve_ps adds spacing above the estimated floor.
    """
    if not bounds or not all(bank.get("relays") for bank in bounds):
        raise ValueError("expected paired timing for every pulse bank")
    if type(reserve_ps) is not int or reserve_ps < 0 or (period_ps is not None and reserve_ps):
        raise ValueError("reserve_ps requires a nonnegative integer and no target period")
    rows = [row for bank in bounds for row in bank["relays"]]
    losses = [pulse_schedule._rail_loss(row, "eval") for row in rows]
    floor_ps = max(180, ceil(max(losses)) + guard_ps)
    if eval_width_ps is None:
        eval_width_ps = floor_ps
    elif type(eval_width_ps) is not int or eval_width_ps < floor_ps:
        raise pulse_schedule.Infeasible(f"E width below the {floor_ps} ps startup floor")
    options = dict(guard_ps=guard_ps, eval_width_ps=eval_width_ps, advance_ps=advance_ps)
    plan = pulse_schedule.choose(bounds, period_ps, **options)
    if reserve_ps:
        plan = pulse_schedule.choose(bounds, plan["min_period_ps"] + reserve_ps, **options)
    # Intersect the two linear ramps above 90%, clipping at the supply.
    peak = min(.9 + .6 * (eval_width_ps - loss) /
               (row["eval_rise_slew_ps"] + row["eval_fall_slew_ps"])
               for row, loss in zip(rows, losses, strict=True))
    fast_dwell = min(row["slack_ps"]["fast_rail"] + guard_ps
                     for bank in plan["stages"] for row in bank["relays"])
    plan.update(min_eval_high_90_ps=eval_width_ps - ceil(max(losses)),
                min_eval_peak_ratio=round(min(1., peak), 6),
                min_fast_high_90_ps=fast_dwell)
    return plan
