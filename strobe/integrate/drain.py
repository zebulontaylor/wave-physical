"""Compute result timing at the unloaded top ports relative to the raw source clock."""

import argparse
import csv
from decimal import Decimal
import math
from pathlib import Path
import re

from . import read, screen
from gate import launch
from timing.window import ceil_div
from variation.bounds import PPM

# OpenSTA writes a single triplet when rising and falling delays match.
TRIPLET = r" \(([-.\d]+):[-.\d]+:([-.\d]+)\)"
DELAY = TRIPLET + "(?:" + TRIPLET + ")?"


def extremes(match):
    values = [Decimal(v) * 1000 for v in match.groups() if v is not None]
    if not values or min(values) < 0:
        raise ValueError("missing or negative output delay")
    return min(values), max(values)


def output_limits(raw, clock, count, ppm=0):
    """Include both CLK-to-Q transitions and the extracted wire to each output."""
    windows = []
    for section in raw.split("\n (CELL\n")[1:]:
        name = re.search(r"\(INSTANCE (\w+)\)", section)
        arc = re.search(r"\(IOPATH CLK Q" + DELAY + r"\)", section)
        if not name or not arc:
            continue
        wire = re.search(r"\(INTERCONNECT " + name[1] + r"/Q [^ /]+?" + DELAY + r"\)", raw)
        if wire:
            early, late = extremes(arc)
            first, last = extremes(wire)
            windows.append((early + first, late + last))
    if not windows or len(windows) != count:
        raise ValueError("incomplete output wire or CLK-to-Q coverage")
    return (clock["capture_min_ps"] + math.floor(min(x[0] for x in windows) * (PPM - ppm) / PPM),
            clock["capture_max_ps"] + math.ceil(max(x[1] for x in windows) * (PPM + ppm) / PPM))


def input_window(raw, latencies, short, uncertainty, ppm=0):
    """Offsets at which a new word can arrive relative to its raw source edge."""
    checks = launch.requirements(raw, latencies)
    after, before = [], []
    for pin, row in checks.items():
        first, last = latencies[pin]
        for edge in launch.EDGES:
            setup = max(0, row["SETUP", edge] + 1000 * uncertainty)
            hold = max(0, row["HOLD", edge] + 1000 * uncertainty)
            wire = row["wire", edge]
            change = ceil_div(wire * ppm, PPM)
            before.append(first - wire - change - setup)
            after.append(last - wire + change + hold - 1000 * short)
    return math.ceil(max(after) / 1000), math.floor(min(before) / 1000)


def bounds(report, routed_v, tag):
    """Bound completion and the next possible update from the capture source edge."""
    routed_v = Path(routed_v)
    if screen.digest(routed_v) != report["sha256"]["routed.v"]:
        raise ValueError("routed netlist changed")
    scenario = report["scenarios"][tag]
    point = scenario["point"]
    row = scenario["codes"][point["code"]]
    work = routed_v.parent / scenario["corner"] / str(point["code"])
    raw = work / "raw.sdf"
    if screen.digest(raw) != row["raw_sdf_sha256"]:
        raise ValueError(f"{tag}: changed SDF")
    if screen.digest(work / "clock.tsv") != row["clock_sha256"]:
        raise ValueError(f"{tag}: changed clock timing")
    text = raw.read_text()
    captures = {name + "/D" for name in re.findall(r"\(INTERCONNECT (\w+)/Q [^ /]+ ", text)}
    with (work / "clock.tsv").open() as f:
        clocks = {r["pin"]: (math.floor(Decimal(r["rise_min_ns"]) * 1000000),
                             math.ceil(Decimal(r["rise_max_ns"]) * 1000000))
                  for r in csv.DictReader(f, delimiter="\t")}
    latencies = {p[:-4]: bounds for p, bounds in clocks.items() if p[:-4] + "/D" not in captures}
    timing = screen.clock_ranges(work / "clock.tsv", set(clocks), captures)
    if timing != row["clock"] or len(clocks) != row["annotation"]["flops"]:
        raise ValueError("clock inventory or arrival range changed")
    ppm = report.get("ocv_ppm", 0)
    if ppm:
        # Both banks are now referenced to the raw source, so a shift of
        # the common launch branch no longer cancels from the input window.
        skew = report["skew_ps"]
        roots = row["strobe_rise_fs"]
        launch_error = 1000 * skew + ceil_div(roots["launch"] * ppm, PPM)
        capture_error = skew + ceil_div(roots["capture"] * ppm, 1000 * PPM)
        latencies = {p: (lo - launch_error, hi + launch_error) for p, (lo, hi) in latencies.items()}
        timing["capture_min_ps"] -= capture_error
        timing["capture_max_ps"] += capture_error
    early, late = output_limits(text, timing, len(captures), ppm)
    uncertainty = report["uncertainty_ps"]
    short = point["short_ps"]
    after, before = input_window(text, latencies, short, uncertainty, ppm)
    if ppm:
        after += report["margin_ps"]
        before -= report["margin_ps"]
        uncertainty += report["margin_ps"]
    return dict(input_after_ps=after, input_before_ps=before,
                result_min_ps=early, result_max_ps=late, sample_after_ps=late + uncertainty,
                sample_before_ps=short + early - uncertainty,
                drain_cycles=report["capture_cycles"] + (late + uncertainty) // short + 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", type=Path)
    path = parser.parse_args().table
    report = read(path)
    for tag, scenario in report["scenarios"].items():
        if scenario["point"]:
            print(tag, bounds(report, path.parent / "route" / report["top"] / "routed.v", tag))


if __name__ == "__main__":
    main()
