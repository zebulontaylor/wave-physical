"""Fit the short input phase directly on the loaded CPU burst fixture."""

import json
from dataclasses import asdict, replace

from surfing.burst_clock import bench, fit
from surfing.burst_clock.dual import HERE, Trial, fixture, preset
from surfing.reference import hd
from surfing.tile import trace

TARGET = fit.Target(first=1000, period=760, high=380, select=20)


def update(trim, edges, grid=0.01):
    rise, high, select = edges
    caps = fit.update(trim, rise, high, select, TARGET, grid)
    # Only one clkbuf_4 changes first phase. The original generator used
    # three slower delay cells with a larger summed sensitivity.
    start = round(max(0.5, trim.start + (TARGET.first - rise[0]) / 3.3), 2)
    return replace(caps, start=start)


def tune(dest, replay=False):
    seed = preset(HERE.parent / "direct_fit.json")
    result = {"target": asdict(TARGET), "steps": [], "passed": False}
    for i in range(6):
        work = dest / f"step{i}"
        trial = Trial(trim=seed)
        source = fixture(trial)
        if replay:
            if (work / "run.sp").read_text() != source:
                raise ValueError("changed fit fixture")
            t, s = trace.read_raw(work / "trace.raw", trial.stop())
        else:
            t, s = bench.simulate(work, trial, source=source)
        clock = trace.edges(t, s["ctrl_clk"], 0.9)
        rise = [round(x - trial.origin, 3) for x in clock["rise_ps"]]
        width = trace.widths(clock)
        (select,) = trace.edges(t, s["select"], 0.9)["rise_ps"]
        select = round(select - trial.origin, 3)
        nxt = update(seed, (rise, width, select))
        worst = max(abs(v - TARGET.first - n * TARGET.period) for n, v in enumerate(rise))
        worst = max(
            worst, max(abs(v - TARGET.high) for v in width), abs(select - rise[0] - TARGET.select)
        )
        result["steps"].append(
            {
                "trim_ff": asdict(seed),
                "rise_ps": rise,
                "high_ps": width,
                "select_ps": select,
                "max_error_ps": round(worst, 3),
                "deck_sha256": hd.digest(work / "run.sp"),
                "samples_sha256": trace.payload_sha256(work / "trace.raw"),
            }
        )
        result["passed"] = worst <= 0.3
        (dest / "fit.json").write_text(json.dumps(result, indent=2) + "\n")
        if result["passed"] or seed == nxt:
            break
        seed = nxt
    if not result["passed"]:
        raise ValueError("phase fit did not converge")
    return seed
