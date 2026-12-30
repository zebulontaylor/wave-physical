"""Measure pulse counts, margins and charge of the request-clock experiment."""

import json
from argparse import ArgumentParser
from collections import Counter
from dataclasses import asdict
from math import ceil
from pathlib import Path

from surfing.burst_clock.bench import PERIOD, START, deck, root_load, simulate
from surfing.burst_clock.generator import burst
from surfing.burst_clock.study import cases, estimate
from surfing.compact import launch
from surfing.readout import liberty
from surfing.reference import hd
from surfing.reference.measure import band, energy
from surfing.sync.check import slews, transitions
from surfing.tile import trace
from surfing.tile.measure import span

HERE = Path(__file__).resolve().parent


def hardware(lines=None):
    lines = burst() if lines is None else lines
    counts = Counter(line.split()[-1] for line in lines if line.startswith("X"))
    area = json.loads((HERE.parent / "area/hd.json").read_bytes())
    pitch = area["width_um"] * area["height_um"]
    latch = json.loads((launch.HERE / "constraints.json").read_bytes())["area_um2"]
    value = sum(
        n * (latch if k == "dlxtn_1" else pitch * area["cells"][k]["sites"]) for k, n in counts.items()
    )
    caps = [float(line.split()[-1][:-1]) for line in lines if line.startswith("C")]
    return {"counts": counts, "cell_um2": round(value, 4), "internal_ff": round(sum(caps), 3)}


def check_pin(t, voltage, trial, count):
    """Require full crossings on each accepted slot and no partial pulses anywhere."""
    vdd = trial.supply
    for level in (0.1, 0.5, 0.9):
        events = transitions(trace.edges(t, voltage, vdd * level))
        if voltage[0] >= vdd * level or voltage[-1] >= vdd * level:
            raise ValueError("pin active at transient boundary")
        if events and events[0][0] < trial.origin:
            raise ValueError("pulse before first CPU edge")
        for n, slot in enumerate(trial.slots):
            left = trial.origin + n * PERIOD
            bits = [v for stamp, v in events if left <= stamp < left + PERIOD]
            if bits != [1, 0] * (count if slot == "A" else 0):
                raise ValueError(f"incomplete or extra pulse in {slot} at slot {n}, threshold {level}")
    return trace.edges(t, voltage, vdd / 2)


def enable(trial, t, s):
    vdd = trial.supply
    slew = span(slews(t, s["burst_en"], vdd))
    root = span(slews(t, s["slow_clk"], vdd))
    clock = liberty.ceiling(root)
    constraints = liberty.constraints("dlxtn_1", liberty.ceiling(slew), clock, clock)
    limits = {
        k: v + 20 + ceil(5 + PERIOD / (2000 if k == "low" else 1000)) for k, v in constraints.items()
    }
    margins = {k: [] for k in limits}
    for slot, stamp in zip(trial.slots, trial.roots(), strict=True):
        val, pre, post = band(t, s["burst_en"], stamp, vdd)
        if val != int(slot == "A"):
            raise ValueError(f"wrong enable latch D at {stamp} ps")
        margins["setup"].append(stamp - pre)
        margins["hold"].append(post - stamp)
    margins["low"].append(PERIOD - trial.high)
    return {
        "data_slew_ps": slew,
        "clock_slew_ps": root,
        "guarded_ps": limits,
        "slack_ps": {k: round(min(v) - limits[k], 3) for k, v in margins.items()},
    }


def measure(trial, work):
    if (work / "run.sp").read_text() != deck(trial):
        raise ValueError("wrong deck")
    raw = work / "trace.raw"
    t, s = trace.read_raw(raw, trial.stop())
    vdd = trial.supply
    pins = root_load()[1]["pin_names"]
    keys = [
        "clk",
        "port_clk",
        *pins,
        "cappa",
        "caproot0",
        "caproot1",
        "lc0",
        "lc1",
        "lc2",
        "lc3",
        "sp0",
    ]
    e = {}
    for key in ["burst_g", "select", *keys]:
        e[key] = check_pin(t, s[key], trial, 5 if key in keys else 1)
    source = trace.edges(t, s["slow_clk"], vdd / 2)
    if source["rise_ps"] != trial.roots() or set(trace.widths(source)) != {trial.high}:
        raise ValueError("wrong CPU pulses")
    active, skew = [], []
    for n, stamp in enumerate(trial.roots()):
        if trial.slots[n] != "A":
            continue
        k = len(active)
        indices = range(k * 5, k * 5 + 5)

        def rises(key, indices=indices, stamp=stamp):
            return [round(e[key]["rise_ps"][i] - stamp, 3) for i in indices]

        def high(key, k=k):
            return trace.widths(e[key])[k * 5 : k * 5 + 5]

        for i in indices:
            a = [e[pin]["rise_ps"][i] for pin in pins]
            skew.append(max(a) - min(a))
        select = [round(e["select"][edge][k] - stamp, 3) for edge in ("rise_ps", "fall_ps")]
        active.append(
            {
                "slot": n,
                "generator_ps": rises("clk"),
                "generator_high_ps": high("clk"),
                "port_ps": rises("port_clk"),
                "port_high_ps": high("port_clk"),
                "select_ps": select,
            }
        )

    def charge(name):
        q = energy(t, [-i for i in s[name]], vdd, [r - START for r in trial.roots()[1:]])
        return [q["before_first_edge_pj"], *q["root_intervals_pj"]]

    quiet_peaks = {}
    for i, (slot, start) in enumerate(zip(trial.slots, trial.roots(), strict=True)):
        if slot != "A":
            quiet_peaks[str(i)] = {
                pin: round(
                    max(
                        value
                        for stamp, value in zip(t, s[pin], strict=True)
                        if start <= stamp < start + PERIOD
                    ),
                    6,
                )
                for pin in ("clk", "port_clk", "select")
            }
    return {
        "trial": asdict(trial),
        "inactive_peak_v": quiet_peaks,
        "active": active,
        "checked_pins": len(e),
        "enable": enable(trial, t, s),
        "skew_ps": span(skew),
        "generator_pj": charge("burst_amps"),
        "root_pair_pj": charge("amps"),
        "port_slew_ps": span(slews(t, s["port_clk"], vdd)),
        "deck_sha256": hd.digest(work / "run.sp"),
        "samples_sha256": trace.payload_sha256(raw),
    }


def evaluate(row, prior):
    slack = estimate(row, prior)
    return {
        "projected_slack_ps": slack,
        "passed": min(*row["enable"]["slack_ps"].values(), *slack.values()) >= 0,
    }


def study(dest, run):
    prior = json.loads((HERE.parent / "root_drive/dot.json").read_bytes())
    results = {}
    for name, trial in cases().items():
        path = dest / name
        if run:
            simulate(path, trial)
        row = measure(trial, path)
        results[name] = row | evaluate(row, prior)
    libs = {
        file: hd.digest(dest / "nom" / file) for file in ("latch.spice", "models.spice", "hd.spice")
    }
    if any(
        hd.digest(dest / name / file) != digest or prior["includes_sha256"][file] != digest
        for file, digest in libs.items()
        for name in results
    ):
        raise ValueError("wrong SKY130 model")
    return {"hardware": hardware(), "includes_sha256": libs, "clock": root_load()[1], "cases": results}


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--simulate", action="store_true")
    args = p.parse_args()
    report = study(args.dest, args.simulate)
    (args.dest / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    for name, row in report["cases"].items():
        print(name, row["passed"], row["enable"]["slack_ps"], row["projected_slack_ps"])
    raise SystemExit(int(not report["cases"]["nom"]["passed"]))
