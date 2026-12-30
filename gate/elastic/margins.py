#!/usr/bin/env python3
"""Combine source, tile and separately routed FIFO timing in integer fs."""

from argparse import ArgumentParser
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from gate.elastic.prepare import digest, read, CORNERS
from gate.elastic.check import MODES

SKEW = 20_000


def clock_error(period_fs):
    # 5 ps jitter plus 1000 ppm drift rounded up to the next ps.
    return 5000 + 1000 * ((period_fs + 999999) // 1000000)


def early(delay):
    return delay * 95 // 100


def late(delay):
    return (delay * 105 + 99) // 100


def launch_margins(spec, mode, fall):
    period = spec["period_ps"] * 1000
    offset = {"root": 1, "matched": spec["capture_fs"], "falling": fall}[mode]
    half_error = clock_error(period // 2) if mode == "falling" else 0
    uncertainty = 1000 * spec["uncertainty_ps"]
    margins = []
    for pin in spec["inputs"]:
        q = spec["source_cq_fs"][int(pin["edge"] == "negedge")]
        setup = max(0, uncertainty + pin["setup"])
        hold = max(0, uncertainty + pin["hold"])
        required = pin["clk"] + hold + SKEW + half_error - early(pin["wire"])
        allowed = (period + pin["clk"] - setup - SKEW - clock_error(period)
                   - half_error - late(pin["wire"]))
        margins.append(dict(pin=pin["pin"], edge=pin["edge"],
                            hold_fs=offset + early(q) - required,
                            setup_fs=allowed - offset - late(q),
                            earliest_pin_change_fs=required, latest_pin_change_fs=allowed))
    return {key: fn(margins, key=lambda row: row[key]) for key, fn in
            [("hold_fs", min), ("setup_fs", min),
             ("earliest_pin_change_fs", max), ("latest_pin_change_fs", min)]}


def bridge_margins(spec, fall):
    # The additional falling register is modeled with the source C2Q.
    # Report available wire + D check time, without inventing its physical cell.
    period = spec["period_ps"] * 1000
    high = fall - spec["capture_fs"]
    guard = 1000 * spec["uncertainty_ps"] + SKEW + clock_error(period // 2)
    q = spec["source_cq_fs"]
    return dict(high_fs=high, setup_budget_fs=high - late(max(q)) - guard,
                hold_budget_fs=period - high + early(min(q)) - guard)


def protocol(spec, boundary):
    """The producer holds valid with the data and samples ready on capture clock 0."""
    period = spec["period_ps"] * 1000
    source = spec["source_cq_fs"]
    phase = spec["capture_fs"]
    valid = boundary["inputs"]["in_valid"]
    ready = boundary["outputs"]["in_ready"]
    checks = spec["uncertainty_ps"] * 1000 + SKEW
    return dict(valid_hold_fs=phase + early(min(source)) - SKEW - 1000 * valid["hold_ps"],
                valid_setup_fs=period - phase - late(max(source)) - SKEW
                - 1000 * valid["setup_ps"] - clock_error(period),
                ready_setup_budget_fs=period + phase - checks - clock_error(period)
                - 1000 * ready["late_ps"],
                ready_hold_budget_fs=1000 * ready["early_ps"] - phase - checks)


def fifo_margins(spec, boundary, pins):
    period = spec["period_ps"] * 1000
    if set(pins) != {f"result[{i}]" for i in range(40)}:
        raise ValueError("need all 40 separately loaded tile outputs")
    values = []
    for bit, row in pins.items():
        values.append(dict(bit=bit,
                           hold_fs=(row["early_ps"] - row["hold_ps"]) * 1000 - SKEW,
                           setup_fs=period - (row["late_ps"] + row["setup_ps"]) * 1000
                           - SKEW - clock_error(period)))
    return dict(setup=min(values, key=lambda row: row["setup_fs"]),
                hold=min(values, key=lambda row: row["hold_fs"]),
                period_slack_fs=period - boundary["min_period_ps"] * 1000
                - SKEW - clock_error(period))


def compare(logs, boundary, interface):
    report = read(logs / "transactions.json")
    manifest = read(logs / "manifest.json")
    if report["manifest_sha256"] != digest(logs / "manifest.json"):
        raise ValueError("wrong transaction report")
    tile = report["layout"]
    results = {}
    for corner in CORNERS:
        spec = manifest["corners"][corner]
        rows = report["corners"][corner]
        fall, = set(row["source_fall_fs"] for row in rows)
        cases = {mode: launch_margins(spec, mode, fall) for mode in MODES}
        fifo, = (v["5"] for k, v in boundary["corners"].items() if k.startswith(corner + "_"))
        results[corner] = dict(source=cases, bridge=bridge_margins(spec, fall),
                               matched_protocol=protocol(spec, fifo),
                               loaded_fifo=fifo_margins(spec, fifo, interface[tile][corner]["5"]))
    return results


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path)
    parser.add_argument("--boundary", type=Path, default=ROOT / "build/boundary/k2")
    args = parser.parse_args()
    paths = [args.boundary / f for f in ("results.json", "interface.json")]
    data = compare(args.logs, *map(read, paths))
    results = dict(sha256={p.name: digest(p) for p in paths}, corners=data)
    (args.logs / "interface_margins.json").write_text(json.dumps(results, indent=2) + "\n")
    for corner, result in data.items():
        print(corner, result["loaded_fifo"], result["bridge"])
        for mode, row in result["source"].items():
            print(mode, row["hold_fs"], row["setup_fs"])
