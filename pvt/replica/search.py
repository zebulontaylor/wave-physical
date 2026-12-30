"""Fit the three anchor points, then predict the other characterized conditions."""

import argparse
from hashlib import sha256
from itertools import product
from pathlib import Path
import math

from budget import BUILD, LIB, INPUTS, MANIFEST, ROOT, error_fs, load, margins
from nldm import Library, OutsideTable
from ring import A, B, CELLS, CLOCK, DELAY, EN, INV, NAND, PATHS, widths
from slew import launch, pulse_widths, sta

STAGES = ("nor2_1.A", "nor2_1.B", NAND, EN, INV, A, B, "clkbuf_4.A")
LAYOUT = "tile_cm3100"


def simple():
    """One repeated cell after zero or more identical delay cells."""
    prefixes = [[]] + [[DELAY] * n for n in range(1, 3)] + [[CLOCK] * n for n in range(1, 6)]
    for pin, head in product(STAGES, prefixes):
        step = 1 if pin in (A, B, "clkbuf_4.A") else 2
        for n in range(step, 41, step):
            yield head + [pin] * n


def score(row, values):
    """Symmetric fractional reserve after duration guards, at fixed duty."""
    high, low, _, _ = values
    period = high + low

    def cost(ps):
        return error_fs(ps * 1000) / 1000

    pulse = row["pulse_min_period_ps"] / 2
    return min((period - cost(period) - row["min_period_ps"]) / period,
               (row["max_period_ps"] - period - cost(period)) / period,
               (high - cost(high) - pulse) / high, (low - cost(low) - pulse) / low)


def select(libs, rows, paths, names, loads):
    """Keep only candidates that can still beat the best fully tested score."""
    best = 0
    chosen = None
    count = 0
    for path in paths:
        count += 1
        minimum = math.inf
        for cap, name in product(loads, names):
            try:
                reserve = score(rows[name], widths(libs[name], path, cap))
            except OutsideTable:
                break
            minimum = min(minimum, reserve)
            if minimum <= best:
                break
        else:
            chosen, best = path, minimum
    if not chosen:
        raise ValueError("no positive-margin path")
    return dict(path=chosen, candidates=count, selection_points=list(names), wire_ff=loads,
                worst_reserve_ppm=math.floor(best * 1e6))


def inputs(rows):
    """Load all 208 width checks and reference-clock skew from each routed report."""
    archived = sta.read(sta.DESIGNS[LAYOUT] / "manifest.json")
    clocks = {n + "/CLK" for n in archived["launches"] + archived["captures"]}
    capture = archived["captures"][0]
    for name, row in rows.items():
        work = ROOT / "build/pvt/datapath" / LAYOUT / name
        pulse = sta.check_pulses(work / "pulse.rpt", clocks, sta.UNCERTAINTY)
        if pulse["min_period_ps"] != row["pulse_min_period_ps"]:
            raise ValueError(f"{name}: wrong pulse report")
        row["pulse_fs"] = pulse_widths(work / "pulse.rpt", row["pulse_min_period_ps"])
        sdf = work / "gate.sdf"
        if sta.digest(sdf) != row["sdf_sha256"]:
            raise ValueError(f"{name}: wrong clock delays")
        row["capture_latency_fs"] = launch.clock_insertions(sdf.read_text(), [capture])[capture]


def point(lib, row, path, wire_ff=1.0, caps=None):
    values = widths(lib, path, wire_ff, caps)
    high, low, rise, fall = [round(v * 1000) for v in values]
    t = high + low
    timing = margins(row, [(0, high), (t, t + high), (2*t, 2*t + high)])
    return dict(high_fs=high, low_fs=low, rise_fs=rise, fall_fs=fall, period_fs=t,
                reserve_ppm=math.floor(score(row, values) * 1e6),
                slack_fs=timing["slack_fs"], passed=timing["passed"])


def analyze(layout):
    manifest, rows = load()
    inputs(rows)
    anchors = [n for n in manifest if manifest[n]["anchor"]]
    names = [n for n in manifest if manifest[n]["in_range"]]
    libs = {key: Library(LIB / item["file"], item["sha256"], CELLS)
            for key, item in manifest.items()}
    output = dict(tile_sha256=sha256(INPUTS.read_bytes()).hexdigest(),
                  libraries_sha256=sha256(MANIFEST.read_bytes()).hexdigest(),
                  anchors=anchors, in_range=names, corners={})
    selection = select(libs, rows, simple(), anchors, [1.0, 0.9, 1.1])
    if selection["path"] != PATHS["held"]:
        raise ValueError("unexpected anchor loop")
    output.update(selection=selection, layout=layout)
    for name, row in rows.items():
        scenarios = {}
        for style, path in PATHS.items():
            if style == "held":
                nominal = point(libs[name], row, path)
                nominal["load_reserve_ppm"] = [point(libs[name], row, path, w)["reserve_ppm"]
                                                for w in (0.9, 1.1)]
            else:
                nominal = point(libs[name], row, path, caps=layout["caps_ff"])
            scenarios[style] = nominal
        output["corners"][name] = dict(pulse_fs=row["pulse_fs"], capture_latency_fs=row["capture_latency_fs"],
                                       estimates=scenarios)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    args = parser.parse_args()
    from layout import inspect
    data = analyze(inspect(args.layout, "fixed"))
    BUILD.mkdir(parents=True, exist_ok=True)
    sta.dump(BUILD / "predictions.json", data)
    for key, details in data["corners"].items():
        print(key, {k: (v["period_fs"], v["reserve_ppm"]) for k, v in details["estimates"].items()})
