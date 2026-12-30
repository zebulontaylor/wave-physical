"""Compare data and timing threshold shifts at a fixed dot-product read phase."""

import json
import sys
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from surfing.lean.limits import timing_minimum
from surfing.lean_ocv.run import pulses, summarize, window
from surfing.lean_pvt.signals import carry, clocks
from surfing.lean_tracking import design, sign
from surfing.optimized.rates import read_trial
from surfing.reference.measure import shift_readbacks
from surfing.tile.measure import span
from surfing.tile.trace import events, read_raw
from surfing.trim.run import aperture

READ = 1500
DIFFERENTIAL = ("nominal", "slow_data", "fast_data")
PERIOD_CASES = {480: tuple(design.CASES), 460: DIFFERENTIAL, 440: DIFFERENTIAL}


def digest(shifts):
    return sha256(json.dumps(sorted(shifts.items())).encode()).hexdigest()


def populations(d):
    return {
        name: {"n": sum(x > 0 for x in shifts.values()), "p": sum(x < 0 for x in shifts.values())}
        for name, shifts in design.transistors(d).items()
    }


def compare(nominal, row):
    """Compare all complete ordered pulse sequences to the same nominal launches."""
    for key in ("graph_sha256", "includes_sha256", "pins", "source", "ngspice"):
        if row[key] != nominal[key]:
            raise ValueError(f"Unmatched {key}")
    base, observed = nominal["edges"], row["edges"]
    stages = []
    for level, pins in enumerate(row["pins"]["leaves"][1:], 1):
        data, timing, excluded = [], [], []
        for pin in pins:
            pair = ("t" + pin[1:], "n" + pin[1:])
            a, b = events(pair, base), events(pair, observed)
            if [e[2] for e in a] != [e[2] for e in b]:
                excluded.append(int(pin[1:]))
                continue
            data.extend(y[0] - x[0] for x, y in zip(a, b, strict=True))
            timing.extend(
                y - x for x, y in zip(base[pin]["rise_ps"], observed[pin]["rise_ps"], strict=True)
            )
        item = {"level": level, "events": len(data), "excluded": excluded}
        if data:
            item.update(
                data_rise_ps=span(data),
                assist_rise_ps=span(timing),
                relative_ps=span([x - y for x, y in zip(data, timing, strict=True)]),
            )
        stages.append(item)
    return stages


def read_control(d, row, t, v, delay):
    trial = read_trial(d, t, v, row["edges"], *divmod(delay, d["source"]["period_ps"]))
    control = {"delay_ps": delay, "passed": trial["passed"]}
    if trial["passed"]:
        control.update(
            guard_ps=[
                round(min(q["time_ps"] - q["stable_ps"][0] for q in trial["q"]), 3),
                round(min(q["stable_ps"][1] - q["time_ps"] for q in trial["q"]), 3),
            ]
        )
    else:
        control.update(
            failure=trial["failure"],
            wrong=sum(r["wrong_mask"].bit_count() for r in trial["samples"]),
            unsettled=sum(r["unsettled_mask"].bit_count() for r in trial["samples"]),
        )
    control["guarded"] = control["passed"] and min(control["guard_ps"]) >= 20
    return control


def observe(d, folder):
    """Check the held-input dot, including every alias and timing pin."""
    period = d["source"]["period_ps"]
    d["probes"] = [prefix + str(n["id"]) for n in d["graph"]["nodes"] for prefix in "tnf"]
    r = design.connected.measure_design(
        d, "tail3_dot4", design.PROFILE, folder, 3, READ - 3 * period
    )
    t, v = read_raw(folder / "trace.raw", d["source"]["stop_ps"])
    clock_stats = clocks(d, t, v, allow_runts=True)
    result = summarize(r)
    # The generic recovery checker labels unnumbered TX cells with the tile default.
    for counts in result["data_gaps"].values():
        if "surf_tx4" in counts:
            counts["surf_tx2"] = counts.pop("surf_tx4")
    result.update(
        read_ps=READ,
        pulses=pulses(d, r),
        clock_pulses=clock_stats,
        timing_minimum=timing_minimum(r, t, v),
        q_aperture=aperture(d, t, v),
        read_controls=[
            read_control(d, r, t, v, x) for x in sorted({READ, 3 * period, 1510, 1520, 1540})
        ],
    )
    if not r["passed"]:
        result["reads"] = r["diagnostic"]["reads"]
    # Repeat the complete check at the common tile read. A valid static Q
    # sample alone cannot establish pulse identity or dynamic-node recovery.
    alternate = design.connected.measure_design(
        d, "tail3_dot4", design.PROFILE, folder, 3, 1520 - 3 * period
    )
    if alternate["samples_sha256"] != r["samples_sha256"]:
        raise ValueError("Read trials must share one raw trace")
    result["at_1520"] = {
        k: alternate[k] for k in ("accepted", "failure", "guard_ps") if k in alternate
    }
    # Retain the late carry, the bit-0 relay chain and every output.
    keys = [
        "clk",
        "f301",
        "f304",
        "f309",
        *(c + str(i) for i in (288, 290, 291, 294, 304) for c in "tn"),
        *(p for pair in d["pins"]["outputs"] for p in pair),
        *d["pins"]["q"],
    ]
    result["edges"] = {k: r["edges"][k] for k in keys}
    result["q_thresholds"] = r["q_thresholds"]
    if any("runts" in x for x in clock_stats.values()) and r["accepted"]:
        raise ValueError("Runt timing pulse on an accepted trial")
    return r, result, t, v


def trial(case, period=480, wn=0.95, saved=True, name=None):
    folder = design.BUILD / (name or case)
    d = design.simulate(case, folder, period, wn, saved)
    r, result, t, v = observe(d, folder)
    verified = {key: float(x) for key, x in shift_readbacks((folder / "run.log").read_text())}
    result.update(
        data_mv=design.CASES[case][0],
        timing_mv=design.CASES[case][1],
        verified_count=len(verified),
        verified_sha256=digest(verified),
        verified_by_mv=Counter(str(round(v * 1000)) for v in verified.values()),
        carry=carry(d, t, v),
    )
    return r, result


def run(period, cases, saved=True):
    d = design.nominal(period)
    out = {
        "profile": design.PROFILE,
        "corner": d["corner"],
        "step_ps": d["step_ps"],
        "source": d["source"],
        "temperature_c": d["temperature_c"],
        "supply_v": d["supply_v"],
        "spine_wn_um": d["wn"],
        "data_offset_ps": d["data_offset_ps"],
        "data_pairs": len(d["graph"]["inputs"]) + len(d["graph"]["nodes"]),
        "timing_leaves": sum(map(len, d["pins"]["leaves"])),
        "inventory": design.connected.inventory(d["deck"]),
        "mos": populations(d),
        "trials": {},
    }
    intervals = []
    for case in cases:
        name = case if period == 480 else f"{case}_{period}"
        row, result = trial(case, period, saved=saved, name=name)
        if case == "nominal":
            nominal = row
        else:
            result["minus_nominal"] = compare(nominal, row)
        out["trials"][case] = result
        if "outputs" in row and row["launch_guard_passed"] and result["q_aperture"]["q_passed"]:
            intervals.append(result["q_aperture"]["raw_read_ps"])
        print(case, period, row["accepted"], row.get("guard_ps"), row.get("failure"), flush=True)
    if len(intervals) == len(cases):
        out["shared_read"] = window(intervals)
    return out


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("period", type=int, choices=PERIOD_CASES)
    p.add_argument("--simulate", action="store_true", help="replace local raw files")
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    data = run(args.period, PERIOD_CASES[args.period], saved=not args.simulate)
    if args.period == 480:
        data["sign"] = sign.measure(saved=not args.simulate)
    dest = args.out or design.BUILD / f"tt{args.period}.json"
    dest.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
