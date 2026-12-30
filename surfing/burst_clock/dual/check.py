"""Check phase and rearm of the shortened input path at the dual-issue CPU boundary."""

import json
from argparse import ArgumentParser
from dataclasses import asdict
from math import ceil
from pathlib import Path

from surfing.burst_clock import bench, control
from surfing.burst_clock.check import hardware
from surfing.burst_clock.dual import Trial, burst, fixture, short_tail
from surfing.burst_clock.dual.tune import TARGET, tune
from surfing.burst_clock.study import map_caps, quantize
from surfing.readout import liberty
from surfing.reference import hd
from surfing.reference.measure import band, energy
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span


def cases(trim):
    rounded = quantize(0.25, short_tail(trim))
    return {
        "shortQ": Trial("AA", trim=rounded, period=5200, pre=400, hold_request=True),
        "shortQplus1": Trial(
            "AA", trim=map_caps(lambda v: v * 1.01, rounded), period=5200, pre=400, hold_request=True
        ),
        "shortQminus1": Trial(
            "AA", trim=map_caps(lambda v: v * 0.99, rounded), period=5200, pre=400, hold_request=True
        ),
        "cpu5500": Trial("AAI", trim=trim, pre=400, hold_request=True),
        "stress5500": Trial("AA", trim=trim),
        "cpu5300": Trial("AA", trim=trim, period=5300, pre=400, hold_request=True),
        "cpu5200": Trial("AA", trim=trim, period=5200, pre=400, hold_request=True),
        "short5200": Trial("AAI", trim=short_tail(trim), period=5200, pre=400, hold_request=True),
        "shortStress5200": Trial("AA", trim=short_tail(trim), period=5200),
        "minus1": Trial(trim=map_caps(lambda v: v * 0.99, trim)),
        "plus1": Trial(trim=map_caps(lambda v: v * 1.01, trim)),
        "minus5": Trial(trim=map_caps(lambda v: v * 0.95, trim)),
        "plus5": Trial(trim=map_caps(lambda v: v * 1.05, trim)),
    }


def run(dest, trial):
    return bench.simulate(dest, trial, source=fixture(trial))


GUARD = 20
MIN_LAUNCH = 577 + 255


def pin(t, voltage, tr, count):
    """Reject missing or extra pulses at any threshold, including idle slots."""
    active = [i for i, slot in enumerate(tr.slots) if slot == "A"]
    marks = {}
    for level in (0.1, 0.5, 0.9):
        v = level * tr.supply
        e = trace.edges(t, voltage, v)
        if voltage[0] >= v or voltage[-1] >= v:
            raise ValueError("activity at transient boundary")
        if [bit for _, bit in transitions(e)] != [1, 0] * count * len(active):
            raise ValueError(f"wrong number of full pulses at {level}")
        if [int((stamp - tr.origin) // tr.period) for stamp in e["rise_ps"]] != [
            i for i in active for _ in range(count)
        ]:
            raise ValueError(f"unexpected pulse in CPU slot at {level}")
        marks[level] = e
    return marks


def enable(tr, t, s):
    """Apply the same enable guards as the DOT4 bench at the new period."""
    root = span(slews(t, s["slow_clk"], tr.supply))
    slew = span(slews(t, s["burst_en"], tr.supply))
    clock = liberty.ceiling(root)
    bounds = liberty.constraints("dlxtn_1", liberty.ceiling(slew), clock, clock)
    limits = {
        k: v + GUARD + ceil(5 + tr.period / (2000 if k == "low" else 1000)) for k, v in bounds.items()
    }
    valid = {"setup": [], "hold": [], "low": [tr.period - tr.high]}
    for slot, stamp in zip(tr.slots, tr.roots(), strict=True):
        bit, start, end = band(t, s["burst_en"], stamp, tr.supply)
        if bit != int(slot == "A"):
            raise ValueError(f"wrong enable value at {stamp}")
        valid["setup"].append(stamp - start)
        valid["hold"].append(end - stamp)
    return {
        "data_slew_ps": slew,
        "clock_slew_ps": root,
        "guarded_ps": limits,
        "slack_ps": {k: round(min(vals) - limits[k], 3) for k, vals in valid.items()},
    }


def loaded(trim):
    return hardware(
        burst(trim)
        + [line for line in control.drive(True) if not line.startswith(("Cmacro", "Cbank", "Csel_out"))]
    )


def measure(tr, path):
    if (path / "run.sp").read_text() != fixture(tr):
        raise ValueError("wrong clock deck")
    t, s = trace.read_raw(path / "trace.raw", tr.stop())
    roots = tr.roots()
    cpu = trace.edges(t, s["slow_clk"], tr.supply / 2)
    if cpu["rise_ps"] != roots or set(trace.widths(cpu)) != {tr.high}:
        raise ValueError("incorrect CPU edge or pulse width")
    active = [r for slot, r in zip(tr.slots, roots, strict=True) if slot == "A"]
    n = len(active)
    for k, count in [("burst_g", 1), ("clk", 5)]:
        pin(t, s[k], tr, count)
    clk = pin(t, s["ctrl_clk"], tr, 5)
    mux = pin(t, s["select"], tr, 1)
    rise = clk[0.5]["rise_ps"]
    high = trace.widths(clk[0.5])
    gap = [rise[i + 1] - rise[i] for i in range(5 * n) if i % 5 != 4]
    low = [rise[i + 1] - clk[0.5]["fall_ps"][i] for i in range(5 * n) if i % 5 != 4]
    starts = [rise[5 * i] - stamp for i, stamp in enumerate(active)]
    select = [mux[0.5]["rise_ps"][i] - rise[5 * i] for i in range(n)]
    end = [mux[0.5]["fall_ps"][i] - stamp for i, stamp in enumerate(active)]
    settled = [mux[0.1]["fall_ps"][i] - stamp for i, stamp in enumerate(active)]
    tail = [clk[0.1]["fall_ps"][5 * i + 4] - stamp for i, stamp in enumerate(active)]
    drain = [mux[0.9]["fall_ps"][i] - stamp - tail[i] for i, stamp in enumerate(active)]
    # Clear can release after the next CPU edge, provided it releases
    # before tap 1 asserts set. Both signals are active low.
    reset = trace.edges(t, s["burst_clr_n"], tr.supply * 0.9)
    latch = trace.edges(t, s["burst_set_n"], tr.supply * 0.9)
    if len(reset["fall_ps"]) != n or len(latch["fall_ps"]) != n:
        raise ValueError("unexpected reset or set pulse")
    before = [latch["fall_ps"][i] - reset["rise_ps"][i] for i in range(n)]
    after = [reset["fall_ps"][i] - latch["rise_ps"][i] for i in range(n)]
    margins = enable(tr, t, s)
    slack = {
        "launch": min(starts) - MIN_LAUNCH,
        "interval": 6 - max(abs(v - TARGET.period) for v in gap),
        "width": 6 - max(abs(v - TARGET.high) for v in high + low),
        "select": 6 - max(abs(v - TARGET.select) for v in select),
        "drain": min(drain) - GUARD,
        "rearm": tr.period - max(settled) - GUARD,
        "latch": min(before + after) - GUARD,
    }
    charge = {
        k: energy(t, [-v for v in s[k]], tr.supply, roots)["supply_energy_pj"]
        for k in ("burst_amps", "feed_amps")
    }
    return {
        "inputs": asdict(tr),
        "first_ps": span(starts),
        "period_ps": span(gap),
        "high_ps": span(high),
        "low_ps": span(low),
        "slew_ps": span(slews(t, s["ctrl_clk"], tr.supply)),
        "select_from_first_ps": span(select),
        "select_rise_slew_ps": span(slews(t, s["select"], tr.supply)[:n]),
        "select_end_ps": span(end),
        "select_low_ps": span(settled),
        "clock_low_ps": span(tail),
        "clear_to_set_ps": span(before),
        "set_to_clear_ps": span(after),
        "enable": margins,
        "slack_ps": {k: round(v, 3) for k, v in slack.items()},
        "energy_pj": charge,
        "per_burst_pj": round(sum(charge.values()) / n, 6),
        "passed": min(*slack.values(), *margins["slack_ps"].values()) >= 0,
        "deck_sha256": hd.digest(path / "run.sp"),
        "samples_sha256": trace.payload_sha256(path / "trace.raw"),
    }


def screen(dest, replay=False):
    trim = tune(dest, replay)
    rows = {}
    for name, tr in cases(trim).items():
        if not replay:
            run(dest / name, tr)
        rows[name] = measure(tr, dest / name)
    includes = {
        file: hd.digest(dest / "cpu5500" / file) for file in ("models.spice", "hd.spice", "latch.spice")
    }
    if any(
        hd.digest(dest / name / file) != checksum
        for name in rows
        for file, checksum in includes.items()
    ):
        raise ValueError("inconsistent model files")
    return {
        "hardware": loaded(trim),
        "short_hardware": loaded(short_tail(trim)),
        "macro_load_ff": 82.12,
        "capture_load_ff": 121.408,
        "mux_load_ff": 12,
        "minimum_launch_ps": MIN_LAUNCH,
        "guard_ps": GUARD,
        "includes_sha256": includes,
        "cases": rows,
    }


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    saved = screen(args.dest, args.replay)
    (args.dest / "results.json").write_text(json.dumps(saved, indent=2) + "\n")
    for name, row in saved["cases"].items():
        print(
            name, row["passed"], row["first_ps"], row["period_ps"], row["slack_ps"], row["per_burst_pj"]
        )
    raise SystemExit(
        int(not all(saved["cases"][k]["passed"] for k in ("cpu5500", "cpu5300", "short5200")))
    )
