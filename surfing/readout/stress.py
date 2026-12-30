"""Check the registered tile against the nine held-input transfer vectors."""

import argparse
from bisect import bisect_left, bisect_right
import json
from math import isfinite
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from surfing.readout import registered as reg
from surfing.extracted.check import reads

GUARD = 20


def witness(time, signals, pins=("t331", "n331")):
    """Keep the reset voltage on both rails at their lowest joint sample in every gap."""
    half = {pin: reg.trace.edges(time, signals[pin], reg.VDD / 2) for pin in pins}
    pulses = reg.trace.events(pins, half)
    gaps = []
    for j, ((a, width, _), (b, _, _)) in enumerate(zip(pulses, pulses[1:])):
        start = bisect_right(time, a + width)
        end = bisect_left(time, b)
        if start >= end:
            raise ValueError(f"overlapping pulses on {pins} after word {j}")
        index = min(range(start, end), key=lambda k: max(signals[p][k] for p in pins))
        gaps.append(
            dict(
                after=j, time_ps=round(time[index], 3), volts=[round(signals[p][index], 9) for p in pins]
            )
        )
    return dict(rails=half, gaps=gaps)


def recoveries(t, s):
    """Keep all gaps on the original pair and any pair failing the 10% rule."""
    selected = {}
    for pin in sorted(s):
        if re.fullmatch(r"t\d+", pin):
            comp = "n" + pin[1:]
        elif re.fullmatch(r"pin_xg\d+_[abc]t", pin):
            comp = pin[:-1] + "f"
        else:
            continue
        record = witness(t, s, (pin, comp))
        if comp == "n331" or any(max(sample["volts"]) >= 0.18 for sample in record["gaps"]):
            selected[comp] = record
    return selected


def measure(work):
    result = reg.read(work / "results.json")
    src = result["source"]
    if not result.get("stress") or src["words"][:-3] != reg.operands("tile", True):
        raise ValueError("wrong transfer deck")
    path = work / "trace.raw"
    if reg.trace.payload_sha256(path) != result["samples_sha256"]:
        raise ValueError("wrong stress waveform")
    t, s = reg.trace.read_raw(path, src["stop_ps"])
    words = src["words"][:-3]
    wanted = [reg.connected.run.graph.reference("tile", x) for x in words]
    delay = src["period_ps"] * 4 + 160
    roots = reg.replay.roots(result)[:-3]
    pins = [f"out{i}" for i in range(40)]
    trials = [
        reads(t, s, pins, [r + delay + shift for r in roots], wanted, reg.VDD)
        for shift in (-GUARD, 0, GUARD)
    ]
    common = reg.wire.common_reads(t, s, pins, wanted, roots, reg.VDD)
    return dict(
        samples_sha256=result["samples_sha256"],
        guard_ps=GUARD,
        read_ps=delay,
        port_samples=trials,
        common_ps=[reg.span(x) for x in common],
        recovery=recoveries(t, s),
    )


def verify(result, data):
    """Match all registered words and reconstruct the failed reset counts."""
    words = reg.operands("tile", True)
    if (
        not result.get("stress")
        or result["source"]["words"] != words + [words[-1]] * 3
        or data["samples_sha256"] != result["samples_sha256"]
        or data["guard_ps"] != GUARD
        or data["read_ps"] != result["output"]["read_ps"]
    ):
        raise ValueError("unrelated stress evidence")
    delay = data["read_ps"]
    if result["output"]["common_ps"] not in data["common_ps"] or not any(
        a <= delay - GUARD and delay + GUARD <= b for a, b in data["common_ps"]
    ):
        raise ValueError("incomplete +/-20 ps output aperture")
    roots = reg.replay.roots(result)[:-3]
    for rows, shift in zip(data["port_samples"], (-GUARD, 0, GUARD), strict=True):
        for row, w, root in zip(rows, words, roots, strict=True):
            want = reg.connected.run.graph.reference("tile", w)
            if (
                row["time_ps"] != root + delay + shift
                or int(row["expected"], 16) != want
                or int(row["high"], 16) != want
                or int(row["unknown"], 16)
                or row["bad_bits"]
            ):
                raise ValueError("incorrect registered word")
    checks = {"data_overlap": "gates", "sink_overlap": "logic_inputs"}
    misses = {key: [] for key in checks}
    peaks = {}
    for comp, record in data["recovery"].items():
        if re.fullmatch(r"n\d+", comp):
            pin, key = "t" + comp[1:], "data_overlap"
        elif re.fullmatch(r"pin_xg\d+_[abc]f", comp):
            pin, key = comp[:-1] + "t", "sink_overlap"
        else:
            raise ValueError("unexpected reset probe")
        family = result["quality"][checks[key]]
        pulses = reg.trace.events([pin, comp], record["rails"])
        if len(pulses) != len(words) + 3 or len(record["gaps"]) != len(pulses) - 1:
            raise ValueError("missing pulse or reset gap")
        for marks in record["rails"].values():
            if len(marks["peak_v"]) != len(marks["rise_ps"]) or any(
                not isfinite(v) or v < family["min_peak"]["volts"] for v in marks["peak_v"]
            ):
                raise ValueError("invalid peak")
        for j, gap in enumerate(record["gaps"]):
            a, width, _ = pulses[j]
            if (
                gap["after"] != j
                or not a + width < gap["time_ps"] < pulses[j + 1][0]
                or len(gap["volts"]) != 2
                or not all(isfinite(v) for v in gap["volts"])
            ):
                raise ValueError("invalid reset measurement")
            volts = max(gap["volts"])
            peaks[comp] = max(peaks.get(comp, 0), volts)
            if volts >= 0.18:
                active = pin if pulses[j + 1][2] else comp
                misses[key].append((volts, active, j + 1, comp))
    if "n331" not in peaks:
        raise ValueError("missing original rail pair")
    for key, items in misses.items():
        count = len({row[-1] for row in items})
        if result["errors"].get(key, 0) != count:
            raise ValueError("different reset failure count")
        if count:
            volts, pin, j, _ = max(items)
            if (
                dict(volts=round(volts, 5), pin=pin, pulse_index=j)
                != result["quality"][checks[key]]["max_reset"]
            ):
                raise ValueError("different worst reset gap")
    return dict(rail331_v=peaks["n331"], failed_gaps={key: len(items) for key, items in misses.items()})


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("work", type=Path)
    args = p.parse_args()
    data = measure(args.work)
    result = reg.read(args.work / "results.json")
    print(json.dumps(data, indent=2, allow_nan=False))
    verify(result, data)
