"""Schedule return-to-zero pulse banks separated by static logic."""

import json
from math import ceil, floor, isfinite
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from .check import READ_GUARD_PS
from .schedule import _parse


class Infeasible(ValueError):
    """No pulse schedule meets the requested timing constraints."""


def check_annotation(report, design):
    """Only disconnected primary inputs can lack wire parasitics."""
    unused = design.get("unused_inputs", [])
    if unused:
        connected = {net for cell in design["cells"] for net in cell["pins"].values()}
        if len(set(unused)) != len(unused) or not set(unused) <= set(design["inputs"]) - connected:
            raise ValueError("duplicate, connected or unknown port listed as unused")
    lines = report.splitlines()
    start = f"Found {len(unused)} unannotated drivers."
    end = "Found 0 partially unannotated drivers."
    if lines.count(start) == lines.count(end) == 1:
        first, last = lines.index(start), lines.index(end)
        if first < last and sorted(line.strip() for line in lines[first + 1:last]) == sorted(unused):
            return
    raise ValueError(f"incomplete SPEF annotation: {report[:1000]}")


def _proxy(cap_ff, slew_ps):
    """Preserve SPEF pins while timing each relay output from its leaf."""
    arc = """
        timing() {{
            related_pin : "{pin}";
            timing_sense : positive_unate;
            cell_rise(scalar) {{ values("0"); }}
            cell_fall(scalar) {{ values("0"); }}
            rise_transition(scalar) {{ values("{slew}"); }}
            fall_transition(scalar) {{ values("{slew}"); }}
        }}"""
    return f"""library(pulse) {{
    delay_model : table_lookup;
    time_unit : "1ns";
    voltage_unit : "1V";
    current_unit : "1mA";
    capacitive_load_unit (1,pf);
    input_threshold_pct_rise : 50;
    input_threshold_pct_fall : 50;
    output_threshold_pct_rise : 50;
    output_threshold_pct_fall : 50;
    slew_lower_threshold_pct_rise : 20;
    slew_upper_threshold_pct_rise : 80;
    slew_lower_threshold_pct_fall : 20;
    slew_upper_threshold_pct_fall : 80;
    cell(pulse_relay) {{
        pin(D) {{ direction : input; capacitance : {cap_ff[0] / 1000}; }}
        pin(E) {{ direction : input; capacitance : {cap_ff[1] / 1000}; }}
        pin(FAST) {{ direction : input; capacitance : {cap_ff[2] / 1000}; }}
        pin(X) {{
            direction : output;
            function : "E & FAST";
            {arc.format(pin="E", slew=slew_ps / 1000)}
            {arc.format(pin="FAST", slew=slew_ps / 1000)}
        }}
    }}
}}"""


def _window(pins, timing):
    arrivals, slews, _, _ = timing
    return (
        floor(min(min(arrivals[p][0] - slews[p][0], arrivals[p][2] - slews[p][1])
                  for p in pins)),
        ceil(max(max(arrivals[p][1] + slews[p][0], arrivals[p][3] + slews[p][1])
                 for p in pins)),
    )


def _clock(pins, timing):
    arrivals, slews, _, _ = timing
    return dict(
        rise_early=floor(min(arrivals[p][0] for p in pins)),
        rise_late=ceil(max(arrivals[p][1] for p in pins)),
        fall_early=floor(min(arrivals[p][2] for p in pins)),
        fall_late=ceil(max(arrivals[p][3] for p in pins)),
        opening=floor(min(arrivals[p][0] - slews[p][0] for p in pins)),
        closing=ceil(max(arrivals[p][3] + slews[p][1] for p in pins)),
    )


def _profile(report):
    """Read full-precision per-pin loads and round 20–80% slew up to ps."""
    pins = {}
    for line in report.splitlines():
        if line.startswith("profile "):
            _, pin, *values = line.split()
            load, rise, fall = map(float, values)
            if pin in pins or not all(isfinite(v) and v >= 0 for v in (load, rise, fall)):
                raise ValueError(f"invalid OpenSTA profile for {pin}")
            pins[pin] = (round(load, 6), ceil(rise), ceil(fall))
    return pins


def estimate(design, liberty, spef=None, *, cap_ff=(1.8, 1.8, 1.8), slew_ps=60,
             x_early_ps=0, x_late_ps=220, reset_early_ps=50, reset_late_ps=300,
             paired=True, profile=False):
    """Time the mapped netlist with ideal wires or a routed or estimated SPEF.

    Relay delays span leaf 50% edges to the output. D, E and FAST loads are
    in fF. Output slew is the 20–80% interval. SPICE checks these assumptions.
    Each bank includes its relay windows in design order. Use paired=False
    to reproduce the bank-wide estimates in older schedules. With profile=True
    include the E, FAST and X net loads and the two pulse slews at each leaf.
    """
    if (len(cap_ff) != 3 or not all(isfinite(v) and v > 0 for v in (*cap_ff, slew_ps)) or
            not all(isfinite(v) for v in (x_early_ps, x_late_ps, reset_early_ps, reset_late_ps)) or
            not 0 <= x_early_ps <= x_late_ps or not 0 <= reset_early_ps <= reset_late_ps):
        raise ValueError("invalid relay timing or pin capacitance")
    design = Path(design)
    graph = json.loads(design.read_text())
    banks = [[] for _ in graph["phases"]]
    if len(banks) != len(graph["evaluates"]):
        raise ValueError("expected one E and FAST root per bank")
    for cell in graph["cells"]:
        if cell["type"] == "pulse_relay":
            if not 0 <= cell["stage"] < len(banks):
                raise ValueError(f"invalid relay bank for {cell['name']}")
            banks[cell["stage"]].append(cell["name"])
    if not banks or not all(banks):
        raise ValueError("empty pulse bank")
    names = [name for bank in banks for name in bank]
    if len(set(names)) != len(names):
        raise ValueError("duplicate pulse relay")
    with TemporaryDirectory() as tmp:
        proxy = Path(tmp) / "proxy.lib"
        proxy.write_text(_proxy(cap_ff, slew_ps))
        env = dict(os.environ, SR_LIB=str(Path(liberty).resolve()), SR_PROXY=str(proxy),
                   SR_SPEF=str(Path(spef).resolve()) if spef else "",
                   SR_ROOTS=" ".join(graph["phases"] + graph["evaluates"]),
                   SR_RELAYS=" ".join(names), SR_PROFILE=str(int(profile)))
        result = subprocess.run(
            ["sta", "-no_init", "-exit", Path(__file__).with_suffix(".tcl").resolve()],
            env=env, cwd=design.parent, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT)
    if result.returncode or "Error:" in result.stdout or "Warning:" in result.stdout:
        raise RuntimeError(result.stdout[:2000])
    if spef:
        check_annotation(result.stdout, graph)
    rising, falling = result.stdout.split("mode FAST")
    evaluate, reset = _parse(rising), _parse(falling)
    pins = _profile(rising) if profile else {}
    bounds = []
    for index, names in enumerate(banks):
        # Only the first cone starts at the primary input. The other cones
        # include the previous relay's E-to-X and FAST-to-X delays.
        rows = []
        for name in names:
            try:
                first, late = _window([name + "/D"], evaluate)
                reset_first, reset_last = _window([name + "/D"], reset)
                enable = _clock([name + "/E"], evaluate)
                fast = _clock([name + "/FAST"], reset)
                if profile:
                    e_cap, e_rise, e_fall = pins[name + "/E"]
                    f_cap, f_rise, f_fall = pins[name + "/FAST"]
                    x_cap = pins[name + "/X"][0]
            except (KeyError, OverflowError, ValueError) as error:
                raise ValueError(f"incomplete OpenSTA timing for {name}: {error}") from error
            rows.append(dict(
                name=name,
                first_ps=first + (x_early_ps if index else 0),
                settled_ps=late + (x_late_ps if index else 0),
                reset_first_ps=reset_first + (reset_early_ps if index else 0),
                reset_settled_ps=reset_last + (reset_late_ps if index else 0),
                rise_early_ps=fast["rise_early"], rise_late_ps=fast["rise_late"],
                fall_early_ps=fast["fall_early"], fall_late_ps=fast["fall_late"],
                eval_early_ps=enable["rise_early"], eval_late_ps=enable["rise_late"],
                eval_opening_ps=enable["opening"], eval_closing_ps=enable["closing"],
                eval_fall_early_ps=enable["fall_early"], eval_fall_late_ps=enable["fall_late"],
                fast_opening_ps=fast["opening"], fast_closing_ps=fast["closing"],
                x_late_ps=enable["rise_late"] + x_late_ps,
                reset_late_ps=fast["fall_late"] + reset_late_ps,
            ))
            if profile:
                rows[-1].update(eval_load_ff=e_cap, fast_load_ff=f_cap, x_load_ff=x_cap,
                                eval_rise_slew_ps=e_rise, eval_fall_slew_ps=e_fall,
                                fast_rise_slew_ps=f_rise, fast_fall_slew_ps=f_fall)
        # Keep the shared output and reset deadlines used by the transient
        # checker, and the bank summaries used by archived plans.
        bank = {key: (min if key.endswith(("_early_ps", "_opening_ps", "first_ps")) else max)(
            row[key] for row in rows) for key in rows[0] if key != "name"}
        if paired:
            bank["relays"] = rows
        else:
            del bank["eval_fall_late_ps"]
        bounds.append(bank)
    return bounds


def _rail_loss(relay, control):
    """Estimate high time lost to leaf skew and 90% crossings, in ps."""
    if control == "eval":
        shrink = relay["eval_late_ps"] - relay["eval_fall_early_ps"]
    else:
        shrink = relay["rise_late_ps"] - relay["fall_early_ps"]
    rise, fall = (relay[f"{control}_{edge}_slew_ps"] for edge in ("rise", "fall"))
    if not all(isfinite(v) and v > 0 for v in (rise, fall)):
        raise ValueError(f"invalid {control} slew at {relay['name']}")
    # A linear ramp takes two thirds of its 20–80% slew from 50% to 90%.
    return shrink + 2 * (rise + fall) / 3


def _limits(relay, bank, first, last, width, guard):
    """Bound the root offsets at one relay before taking the bank maximum."""
    clock_guard = max(20, guard)
    # The transient checks a common deadline for every X. Each relay has
    # its own E closing and FAST fall, including their local skew.
    lead = relay["rise_late_ps"] - relay["eval_early_ps"] + clock_guard
    read = 1
    if "relays" in bank:
        # FAST must begin before E at 10% as well as lead it at 50%.
        lead = max(lead, relay["fast_opening_ps"] - relay["eval_opening_ps"] + 1)
        if last:
            # A zero is readable only from the shared X deadline to FAST fall.
            read = 2 * READ_GUARD_PS
    tail = max(bank["x_late_ps"] + read, width + relay["eval_closing_ps"])
    tail += clock_guard - relay["fall_early_ps"]
    if "relays" in bank:
        # The FAST source must enclose the E source even when FAST has
        # a longer path to every leaf.
        tail = max(width + 1, tail)
    recovery = max(41, bank["reset_late_ps"] - relay["fast_opening_ps"] + guard,
                   relay["fast_closing_ps"] - relay["fast_opening_ps"] + guard)
    first_change = relay["first_ps"] if first else relay["reset_first_ps"]
    limits = dict(setup=relay["settled_ps"] - relay["eval_opening_ps"] + guard,
                  hold=width + relay["eval_closing_ps"] + guard - first_change,
                  lead=lead, tail=tail, recovery=recovery)
    if not first:
        limits["clear"] = relay["reset_settled_ps"] - relay["eval_opening_ps"] + guard
    if "relays" in bank:
        limits["eval_low"] = width + relay["eval_closing_ps"] - relay["eval_opening_ps"] + guard
        limits["eval_high"] = width - 20 + relay["eval_late_ps"] - relay["eval_fall_early_ps"]
        limits["fast_high"] = relay["rise_late_ps"] - relay["fall_early_ps"] - 20
        if "eval_rise_slew_ps" in relay:
            limits["eval_rail"] = ceil(_rail_loss(relay, "eval")) + guard
            limits["fast_rail"] = ceil(_rail_loss(relay, "fast")) + guard
    return limits


def slacks(bounds, schedule):
    """Return guarded slack in ps for every relay, including negative slack.

    Use the same root offsets to compare two layouts or diagnose a manual
    schedule. Setup and hold use the launch and next launch in the first
    bank. Elsewhere they use the preceding bank's E rise and FAST fall.
    Clear checks the preceding word's reset at D.
    """
    period, width, guard = (schedule[k] for k in ("period_ps", "eval_width_ps", "guard_ps"))
    result = []
    prev_eval, prev_fall = 0, period
    for i, (bank, phase, fast_width, start) in enumerate(zip(
            bounds, schedule["phases_ps"], schedule["widths_ps"], schedule["eval_ps"], strict=True)):
        if not bank.get("relays"):
            raise ValueError("per-relay bounds required for slack reporting")
        offsets = dict(setup=start - prev_eval, hold=prev_fall - start,
                       lead=start - phase, tail=phase + fast_width - start,
                       recovery=period - fast_width, eval_low=period, eval_high=width, fast_high=0,
                       eval_rail=width, fast_rail=fast_width)
        if i:
            offsets["clear"] = start + period - prev_fall
        rows = []
        for relay in bank["relays"]:
            limits = _limits(relay, bank, i == 0, i == len(bounds) - 1, width, guard)
            rows.append(dict(name=relay["name"],
                             slack_ps={key: offsets[key] - limit for key, limit in limits.items()}))
        result.append(rows)
        prev_eval, prev_fall = start, phase + fast_width
    return result


def choose(bounds, period_ps=None, guard_ps=30, *, eval_width_ps=200, advance_ps=50,
           calibrated=False):
    """Fit one E pulse into each common data window, including reset travel.

    All offsets are from the word launch at zero. The preceding bank stays
    high until its earliest reset can reach D after the corresponding E
    leaf closes. Old bank-only bounds retain the original conservative fit.

    A measured short E pulse requires calibrated=True. This permits a
    candidate below the 180 ps floor for transient testing. The source
    still needs more than 40 ps for each high and low interval.
    """
    if (not bounds or type(calibrated) is not bool or
            any(type(value) is not int for value in (guard_ps, eval_width_ps, advance_ps)) or
            (period_ps is not None and type(period_ps) is not int) or
            guard_ps <= 0 or advance_ps <= 0):
        raise ValueError("invalid pulse parameters")
    if eval_width_ps <= 40:
        raise ValueError("E width must exceed the 40 ps source ramp")
    if eval_width_ps < 180 and not calibrated:
        raise ValueError("E width below 180 ps requires calibrated=True")
    paired = "relays" in bounds[0]
    if any(("relays" in bank) != paired or (paired and not bank["relays"]) for bank in bounds):
        raise ValueError("expected relay windows for every pulse bank")
    stages = []
    minimum = eval_width_ps + 41
    for i, bank in enumerate(bounds):
        rows = bank["relays"] if paired else [bank]
        limits = [_limits(row, bank, i == 0, i == len(bounds) - 1, eval_width_ps, guard_ps)
                  for row in rows]
        worst = {key: max(row[key] for row in limits) for key in limits[0]}
        if paired:
            for row, limit in zip(rows, limits, strict=True):
                if limit["eval_high"] > eval_width_ps:
                    raise Infeasible(f"{row['name']}/E high time below {eval_width_ps - 20} ps")
                if limit["fast_high"] > 0:
                    raise Infeasible(f"{row['name']}/FAST high time more than 20 ps below root width")
                if limit.get("eval_rail", 0) > eval_width_ps:
                    raise Infeasible(f"{row['name']}/E lacks a guarded high rail")
            minimum = max(minimum, worst["eval_low"])
        gap = max(advance_ps, worst["lead"])
        tail = max(worst["tail"], worst.get("fast_rail", 0) - gap)
        stage = dict(bank, advance_ps=gap, min_tail_ps=tail,
                     recovery_ps=gap + worst["recovery"], min_eval_ps=eval_width_ps - 20)
        minimum = max(minimum, stage["min_tail_ps"] + stage["recovery_ps"])
        if i == 0:
            start = max(gap, worst["setup"])
            first_hold = worst["hold"]
            minimum = max(minimum, start + first_hold)
            launch_cost = first_hold
        else:
            # Delta measures consecutive E rises. Tail measures the time
            # from the previous E rise to the previous FAST fall.
            stage.update(min_delta_ps=worst["setup"], hold_ps=worst["hold"], clear_ps=worst["clear"])
            minimum = max(minimum, worst["hold"] + worst["clear"],
                          worst["setup"] + worst["hold"] + stages[-1]["recovery_ps"])
            if paired:
                # The latest next E is one period later, less the prior
                # FAST recovery and the next hold. It must reach the lead
                # offset even when a slow E tree gives negative spacing.
                launch_cost += stages[-1]["recovery_ps"] + worst["hold"]
                minimum = max(minimum, ceil((launch_cost + gap) / (i + 1)))
        stages.append(stage)
    period = minimum if period_ps is None else period_ps
    if period < minimum:
        raise Infeasible(f"period {period} ps below minimum {minimum} ps")
    earliest = [s["advance_ps"] for s in stages]
    if paired:
        # Propagate the earliest legal root times back through the chain.
        for i in range(len(stages) - 2, -1, -1):
            latest_delta = period - stages[i]["recovery_ps"] - stages[i + 1]["hold_ps"]
            earliest[i] = max(earliest[i], earliest[i + 1] - latest_delta)
        # Center the first E between launch setup and the next launch's hold.
        start = (max(start, earliest[0]) + period - first_hold) // 2
    evaluations = [start]
    tails = []
    for i, (prev, bank) in enumerate(zip(stages, stages[1:]), 1):
        # Center the reset in the available interval, then center E between
        # the latest evaluation or previous reset and the earliest next reset.
        delta = bank["min_delta_ps"]
        if paired:
            delta = max(delta, earliest[i] - evaluations[-1])
        low = max(prev["min_tail_ps"], delta + bank["hold_ps"])
        high = period - prev["recovery_ps"]
        tail = (low + high) // 2
        tails.append(tail)
        left = max(delta, tail - period + bank["clear_ps"])
        right = tail - bank["hold_ps"]
        evaluations.append(evaluations[-1] + (left + right) // 2)
    last = stages[-1]
    tails.append((last["min_tail_ps"] + period - last["recovery_ps"]) // 2)
    phases, widths = [], []
    for stage, start, tail in zip(stages, evaluations, tails, strict=True):
        phases.append(start - stage["advance_ps"])
        width = tail + stage["advance_ps"]
        widths.append(width)
        stage["min_leaf_ps"] = width - 20
        if not paired:
            stage["min_leaf_ps"] += stage["fall_early_ps"] - stage["rise_late_ps"]
    plan = dict(period_ps=period, min_period_ps=minimum, guard_ps=guard_ps,
                phases_ps=phases, widths_ps=widths, eval_ps=evaluations,
                eval_width_ps=eval_width_ps, stages=stages)
    if eval_width_ps < 180:
        plan["calibrated"] = True
    if paired:
        for stage, margins in zip(stages, slacks(bounds, plan), strict=True):
            stage["relays"] = [dict(row, slack_ps=margin["slack_ps"])
                               for row, margin in zip(stage["relays"], margins, strict=True)]
    return plan
