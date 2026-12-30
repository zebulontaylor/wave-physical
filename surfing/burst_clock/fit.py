"""Choose effective capacitances by measuring loaded tap intervals in ngspice."""

import json
from argparse import ArgumentParser
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path

from surfing.burst_clock.bench import START, Trial, deck, simulate
from surfing.burst_clock.generator import Trim, burst
from surfing.burst_clock.study import quantize
from surfing.tile import trace


@dataclass(frozen=True)
class Target:
    first: int = 1200
    period: int = 640
    high: int = 329
    select: int = 250
    count: int = 5


def update(trim, rise, width, select, goal, grid):
    """Correct each half-period locally. Gains are initial ps/fF estimates."""
    if len(rise) != goal.count or len(width) != goal.count:
        raise ValueError(f"calibration requires {goal.count} complete pulses")

    def adjust(value, error, gain):
        return round(max(grid, round(max(0.5, value + error / gain) / grid) * grid), 6)

    caps = list(trim.taps)
    for n in range(goal.count):
        caps[2 * n] = adjust(caps[2 * n], goal.high - width[n], 10.5)
        if n + 1 < goal.count:
            low = rise[n + 1] - rise[n] - width[n]
            caps[2 * n + 1] = adjust(caps[2 * n + 1], goal.period - goal.high - low, 9)
    return Trim(
        adjust(trim.start, goal.first - rise[0], 28),
        tuple(caps),
        adjust(trim.select, rise[0] + goal.select - select, 3),
    )


def pilot(trial):
    """Initial fit on inverter inputs. The independent screen uses routed RC."""
    return "\n".join(
        [
            "SKY130 burst",
            ".option scale=1u klu",
            ".temp 25",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"',
            "Vdd vdd 0 1.8",
            '.include "hd.spice"',
            '.include "latch.spice"',
            "Vsource slow_clk 0 pulse(0 1.8 450p 100p 100p 280p 6200p)",
            "Vrequest request 0 1.8",
            "Vreset reset 0 pwl(0 1.8 30p 1.8 110p 0)",
            *burst(trial.trim, count=trial.count),
            "Cclk clk 0 3f",
            "Xmk clk 0 0 vdd vdd mk clkinv_2",
            "Cmk mk 0 9f",
            "Xmi clk 0 0 vdd vdd mi clkinv_2",
            "Cmi mi 0 20f",
            "Cselect select 0 2f",
            "Xm1 select 0 0 vdd vdd m1 clkinv_2",
            "Cm1 m1 0 30f",
            "Xm2 select 0 0 vdd vdd m2 clkinv_2",
            "Cm2 m2 0 30f",
            ".save v(clk) v(select)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran {trial.step}p {trial.stop()}p 0 {trial.step}p",
            ".end",
            "",
        ]
    )


DOT_TARGET = Target()


def fit(
    dest,
    goal=DOT_TARGET,
    *,
    routed=False,
    grid=0.01,
    iterations=8,
    fixture=None,
    pins=("clk", "select"),
    seed_trim=None,
    tolerance=0.3,
    replay=False,
):
    """Stop on measured convergence. Never accept an unmeasured setting."""
    if not 0 < grid <= 1 or iterations < 1 or not 0 < goal.high < goal.period:
        raise ValueError("invalid calibration grid, iteration count or duty")
    seed = (2.7, 13, 3.5, 9, 3.7, 14, 4.7, 8, 6.7, 8, 4, 6, 3)
    trial = Trial(count=goal.count, step=2 if routed else 6, trim=Trim(3.3, seed, 10))
    if routed:
        # Use a uniform seed to expose the starting offset on a new load.
        trial = replace(trial, trim=Trim(3, (4, 10) * 4 + (4, 8, 4, 6, 3), 10))
    if seed_trim is not None:
        trial = replace(trial, trim=seed_trim)
    if grid != 0.01:
        trial = replace(trial, trim=quantize(grid, trial.trim))
    origin = START if routed else 500
    target = asdict(goal)
    count = target.pop("count")
    load = "dot4_reg" if routed else "inverters"
    report = {
        "target_ps": target,
        "count": count,
        "grid_ff": grid,
        "fixture": pins[0] if fixture else load,
        "steps": [],
        "passed": False,
    }
    build = fixture or (deck if routed else pilot)
    for i in range(iterations):
        work = dest / f"step{i}"
        source = build(trial)
        if replay:
            if (work / "run.sp").read_text() != source:
                raise ValueError(f"wrong deck at {work}")
            t, s = trace.read_raw(work / "trace.raw", trial.stop())
        else:
            t, s = simulate(work, trial, source=source)
        clock = trace.edges(t, s[pins[0]], 0.9)
        rise = [round(v - origin, 2) for v in clock["rise_ps"]]
        width = [round(v, 2) for v in trace.widths(clock)]
        (select,) = trace.edges(t, s[pins[1]], 0.9)["rise_ps"]
        select = round(select - origin, 2)
        nxt = update(trial.trim, rise, width, select, goal, grid)
        worst = max(abs(v - goal.first - n * goal.period) for n, v in enumerate(rise))
        worst = max(worst, max(abs(v - goal.high) for v in width), abs(select - rise[0] - goal.select))
        report["steps"].append(
            {
                "trim_ff": asdict(trial.trim),
                "rise_ps": rise,
                "high_ps": width,
                "select_ps": select,
                "max_error_ps": round(worst, 3),
                "deck_sha256": sha256(source.encode()).hexdigest(),
                "samples_sha256": trace.payload_sha256(work / "trace.raw"),
            }
        )
        report["passed"] = worst <= tolerance
        (dest / "fit.json").write_text(json.dumps(report, indent=2) + "\n")
        if report["passed"] or nxt == trial.trim:
            break
        trial = replace(trial, trim=nxt)
    return report


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--routed", action="store_true")
    p.add_argument("--grid", type=float, default=0.01)
    p.add_argument("--replay", action="store_true")
    for field, value in asdict(Target()).items():
        p.add_argument("--" + field, type=int, default=value)
    args = vars(p.parse_args())
    report = fit(
        args.pop("dest"),
        routed=args.pop("routed"),
        grid=args.pop("grid"),
        replay=args.pop("replay"),
        goal=Target(**args),
    )
    print(json.dumps(report["steps"][-1], indent=2))
    raise SystemExit(int(not report["passed"]))
