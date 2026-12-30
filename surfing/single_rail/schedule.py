"""Schedule pulsed latch banks from OpenSTA arrivals in picoseconds."""

import json
from math import ceil, floor
import os
from pathlib import Path
import subprocess


def _parse(report):
    arrivals, slews, pulse, margins = {}, {}, {}, {}
    for line in report.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "arrival":
            _, pin, *values = fields
            arrivals[pin] = [float(v) * 1000 for v in values]
        elif fields[0] == "constraint":
            _, pin, sense, edge, value = fields
            margins[pin, sense, edge] = float(value)
        elif fields[1:2] == ["(high)"]:
            pulse[fields[0]] = float(fields[2]) * 1000
        elif fields[1:2] == ["^"]:
            # report_slews rounds to 0.01 ns. Allow half a digit and
            # extrapolate a linear 20–80% slew to the 10% and 90% points.
            slews[fields[0]] = [
                (float(fields[i].split(":")[1]) * 1000 + 5) * 2 / 3
                for i in (2, 4)
            ]
    return arrivals, slews, pulse, margins


def _bank(names, timing):
    arrivals, slews, pulse, margins = timing
    rows = []
    for name in names:
        d, gate, q = (name + "/" + pin for pin in ("D", "GATE", "Q"))
        rise_min, rise_max, fall_min, fall_max = arrivals[d]
        rise, rise_end, fall, fall_end = arrivals[gate]
        # The reference clock opens at 0 and closes at 5 ns.
        fall -= 5000
        fall_end -= 5000
        dr_slew, df_slew = slews[d]
        rise_slew, fall_slew = slews[gate]
        qr_slew, qf_slew = slews[q]
        setup = max(margins[d, "max", edge] for edge in ("rise", "fall"))
        hold = max(margins[d, "min", edge] for edge in ("rise", "fall"))
        rows.append(dict(
            early_ps=floor(min(rise_min, fall_min)), late_ps=ceil(max(rise_max, fall_max)),
            first_ps=floor(min(rise_min - dr_slew, fall_min - df_slew)),
            settled_ps=ceil(max(rise_max + dr_slew, fall_max + df_slew)),
            rise_early_ps=floor(rise), rise_late_ps=ceil(rise_end),
            fall_early_ps=floor(fall), fall_late_ps=ceil(fall_end),
            opening_ps=floor(rise - rise_slew), closing_ps=ceil(fall_end + fall_slew),
            min_leaf_ps=ceil(pulse[gate]), min_high_ps=ceil(pulse[gate] + rise_end - fall),
            setup_ps=ceil(setup), hold_ps=ceil(hold),
            q_late_ps=ceil(max(arrivals[q][1] + qr_slew, arrivals[q][3] + qf_slew)),
        ))
    earliest = {"early_ps", "first_ps", "rise_early_ps", "fall_early_ps", "opening_ps"}
    return {key: (min if key in earliest else max)(row[key] for row in rows)
            for key in rows[0]}


def estimate(design, liberty, spef=None):
    """Time mapped.v next to design.json, optionally with the routed SPEF."""
    design = Path(design)
    graph = json.loads(design.read_text())
    banks = [[] for _ in graph["phases"]]
    for cell in graph["cells"]:
        if cell["type"] == "dlxtp_1":
            banks[cell["stage"]].append(cell["name"])
    if not banks or not all(banks):
        raise ValueError("empty latch bank")
    env = dict(os.environ, SR_LIB=str(Path(liberty).resolve()),
               SR_SPEF=str(Path(spef).resolve()) if spef else "",
               SR_DATA=" ".join(graph["inputs"]), SR_PHASES=" ".join(graph["phases"]),
               SR_LATCHES=" ".join(name for bank in banks for name in bank))
    result = subprocess.run(["sta", "-no_init", "-exit", Path(__file__).with_suffix(".tcl").resolve()],
                            env=env, cwd=design.parent, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode or "Error:" in result.stdout:
        raise RuntimeError(result.stdout)
    timing = _parse(result.stdout)
    try:
        return [_bank(bank, timing) for bank in banks]
    except (KeyError, ValueError, OverflowError) as error:
        raise ValueError(f"incomplete OpenSTA timing for {error}") from error


def choose(bounds, period_ps=None, width_ps=None, guard_ps=30):
    """Center each bank in the common window between consecutive words.

    Phase offsets are absolute, so a bank can open several periods after
    launch. A pulse repeats every period with the same width at every root.
    """
    if not bounds or not isinstance(guard_ps, int) or guard_ps <= 0:
        raise ValueError("expected latch banks and positive integer guard")
    if any(value is not None and not isinstance(value, int) for value in (period_ps, width_ps)):
        raise ValueError("period and width must be integer picoseconds")
    minimum = max(stage["min_high_ps"] for stage in bounds) + guard_ps
    width = minimum if width_ps is None else width_ps
    if width < minimum:
        raise ValueError(f"width {width} ps below minimum {minimum} ps")
    stages = []
    for stage in bounds:
        # Require the entire bank to see settled data before the first
        # opening. Also check the library setup edge at the earliest close.
        left = max(stage["settled_ps"] - stage["opening_ps"],
                   stage["late_ps"] + stage["setup_ps"] - width - stage["fall_early_ps"])
        # The next word must stay out through the last closing and hold.
        right = min(stage["first_ps"] - stage["closing_ps"],
                    stage["early_ps"] - stage["hold_ps"] - stage["fall_late_ps"]) - width
        stages.append(dict(stage, earliest_ps=max(0, left + guard_ps),
                           latest_offset_ps=right - guard_ps))
    # Leave room for the 40 ps source ramps, the leaf low interval
    # and output retention until the next opening.
    floor_ps = max(width + 41, *(max(stage["earliest_ps"] - stage["latest_offset_ps"],
                                    stage["q_late_ps"] - stage["opening_ps"] + guard_ps,
                                    width + stage["closing_ps"] - stage["opening_ps"] + guard_ps)
                                for stage in stages))
    period = floor_ps if period_ps is None else period_ps
    if period < floor_ps:
        raise ValueError(f"period {period} ps below minimum {floor_ps} ps")
    phases = []
    previous = 0
    for stage in stages:
        left = stage["earliest_ps"]
        right = period + stage["latest_offset_ps"]
        previous += (left + right) // 2
        phases.append(previous)
    return dict(period_ps=period, width_ps=width, guard_ps=guard_ps,
                phases_ps=phases, stages=stages, min_period_ps=floor_ps)
