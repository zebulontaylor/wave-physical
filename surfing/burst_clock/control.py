"""Clock a 760 ps five-wave CPU load with a second set of capacitances."""

import itertools
import json
from argparse import ArgumentParser
from dataclasses import asdict, replace
from pathlib import Path

from surfing.burst_clock.bench import Trial, simulate, stimuli
from surfing.burst_clock.check import check_pin, enable, hardware
from surfing.burst_clock.fit import Target, fit
from surfing.burst_clock.generator import Trim, burst
from surfing.burst_clock.study import map_caps
from surfing.reference import hd
from surfing.reference.measure import energy
from surfing.sync.check import slews
from surfing.tile import trace
from surfing.tile.measure import span

GOAL = Target(1550, 760, 380, 250)
SEED = Trim(9, (11, 16) * 4 + (12, 8, 4, 6, 3), 10)


def drive(direct=False):
    """Drive the lumped ADD/SUB root and a bank of capture flops together."""
    lines = [
        "Vfeed vdd feed 0",
        "Hfeed feed_amps 0 Vfeed 1",
        "Cpin clk 0 18f" if direct else "Cpin clk 0 2f",
        "Xinput clk 0 0 feed feed drive_in clkinv_2",
        "Cmid drive_in 0 3f",
        "Xd0 drive_in 0 0 feed feed ctrl_clk bufinv_16",
        "Xd1 drive_in 0 0 feed feed ctrl_clk bufinv_16",
        "Xd2 drive_in 0 0 feed feed ctrl_clk bufinv_16",
        "Cmacro ctrl_clk 0 82.12f",
        "Cbank ctrl_clk 0 121.408f",
    ]
    if direct:
        return lines + ["Csel_out select 0 12f"]
    return lines + [
        "Csel select 0 2f",
        "Xsel0 select 0 0 feed feed sel_mid clkbuf_4",
        "Csel_mid sel_mid 0 2f",
        "Xsel1 sel_mid 0 0 feed feed ctrl_sel clkbuf_4",
        "Csel_out ctrl_sel 0 12f",
    ]


def fixture(trial, direct=False):
    pin = "select" if direct else "ctrl_sel"
    return "\n".join(
        [
            "SKY130 HD CPU burst",
            ".option scale=1u klu",
            ".temp 25",
            ".param sky130_fd_pr__nfet_01v8__dlc_rotweak=0 sky130_fd_pr__pfet_01v8__dlc_rotweak=0",
            '.include "models.spice"',
            '.include "hd.spice"',
            '.include "latch.spice"',
            "Vdd vdd 0 1.8",
            *stimuli(trial),
            *burst(trial.trim, count=trial.count),
            *drive(direct),
            f".save v(slow_clk) v(request) v(reset) v(burst_en) v(burst_g) v(clk) v(ctrl_clk) v({pin})",
            ".save v(burst_amps) v(feed_amps) i(vdd)",
            ".control",
            "set num_threads=1",
            ".endc",
            f".tran {trial.step}p {trial.stop()}p 0 {trial.step}p",
            ".end",
            "",
        ]
    )


def measure(trial, path, direct=False):
    pin = "select" if direct else "ctrl_sel"
    if (path / "run.sp").read_text() != fixture(trial, direct):
        raise ValueError("wrong clock load")
    t, s = trace.read_raw(path / "trace.raw", trial.stop())
    n = trial.slots.count("A")
    e = {
        k: check_pin(t, s[k], trial, 1 if k in ("burst_g", pin) else 5)
        for k in ("burst_g", "clk", "ctrl_clk", pin)
    }
    r = e["ctrl_clk"]["rise_ps"]
    sel = e[pin]
    high = trace.widths(e["ctrl_clk"])
    gap = [b - a for i, (a, b) in enumerate(itertools.pairwise(r)) if i % 5 != 4]
    low = [b - a for i, (a, b) in enumerate(zip(e["ctrl_clk"]["fall_ps"], r[1:])) if i % 5 != 4]
    active = [root for slot, root in zip(trial.slots, trial.roots()) if slot == "A"]
    starts = [v - root for v, root in zip(r[::5], active, strict=True)]
    a = [sel["rise_ps"][i] - r[5 * i] for i in range(n)]
    b = [sel["fall_ps"][i] - active[i] for i in range(n)]
    charge = {
        k: energy(t, [-v for v in s[k]], trial.supply, trial.roots())["supply_energy_pj"]
        for k in ("burst_amps", "feed_amps")
    }
    step_error = max(abs(x - GOAL.period) for x in gap)
    width_error = max(abs(x - GOAL.high) for x in high + low)
    latch = enable(trial, t, s)
    return {
        "inputs": asdict(trial),
        "first_ps": span(starts),
        "period_ps": span(gap),
        "high_ps": span(high),
        "low_ps": span(low),
        "slew_ps": span(slews(t, s["ctrl_clk"], trial.supply)),
        "select_from_first_ps": span(a),
        "select_rise_slew_ps": span(slews(t, s[pin], trial.supply)[:n]),
        "select_end_ps": span(b),
        "enable": latch,
        "energy_pj": charge,
        "per_burst_pj": round(sum(charge.values()) / n, 6),
        "passed": (step_error <= 6 and width_error <= 6 and min(latch["slack_ps"].values()) >= 0),
        "deck_sha256": hd.digest(path / "run.sp"),
        "samples_sha256": trace.payload_sha256(path / "trace.raw"),
    }


def screen(dest, trim, replay, direct=False):
    rows = {}
    for name, scale in (("aa", 1), ("cm", 0.99), ("cp", 1.01), ("cm5", 0.95), ("cp5", 1.05)):
        tr = Trial(
            "AAI" if name == "aa" else "AI", trim=map_caps(lambda v, scale=scale: v * scale, trim)
        )
        if not replay:
            simulate(dest / name, tr, source=fixture(tr, direct))
        rows[name] = measure(tr, dest / name, direct)
    lines = burst(trim) + [
        line for line in drive(direct) if not line.startswith(("Cmacro", "Cbank", "Csel_out"))
    ]
    return {
        "hardware": hardware(lines),
        "macro_load_ff": 82.12,
        "capture_load_ff": 121.408,
        "mux_load_ff": 12,
        "cases": rows,
    }


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--replay", action="store_true")
    p.add_argument("--direct", action="store_true", help="drive the 12 fF select load directly")
    args = p.parse_args()
    seed = SEED
    if args.direct:
        nominal = json.loads(Path(__file__).with_name("control_fit.json").read_bytes())
        seed = Trim(**nominal["steps"][-1]["trim_ff"])
    report = fit(
        args.dest / "cpu_fit",
        replace(GOAL, select=20) if args.direct else GOAL,
        routed=True,
        fixture=lambda tr: fixture(tr, args.direct),
        pins=("ctrl_clk", "select" if args.direct else "ctrl_sel"),
        seed_trim=seed,
        replay=args.replay,
    )
    if not report["passed"]:
        raise SystemExit("failed to fit the control clock")
    saved = screen(args.dest, Trim(**report["steps"][-1]["trim_ff"]), args.replay, args.direct)
    (args.dest / "control.json").write_text(json.dumps(saved, indent=2) + "\n")
    for name, row in saved["cases"].items():
        print(name, row["passed"], row["period_ps"], row["high_ps"], row["per_burst_pj"])
    raise SystemExit(int(not saved["cases"]["aa"]["passed"]))
