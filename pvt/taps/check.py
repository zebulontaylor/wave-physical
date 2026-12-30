#!/usr/bin/env python3
"""Replay clock requests and settling checks from the stored sensor timing."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from sensor import check as sensor
from sensor.check import HALF_ERROR_PS, PERIOD_ERROR_PS, REFERENCE_PS, UNCERTAINTY_PS

MANIFEST = HERE.parent / "lib/manifest.json"
CONTROL = ROOT / "sensor/results.json"
JOINT = ROOT / "sensor/integrated.json"
RTL = ROOT.parent / "wave-array/calibration/wave_clock.sv"
PINS = [f"sample{i}/D:{edge}" for i in range(2) for edge in ("rise", "fall")]
CODES = {3: 1, 1: 2, 0: 3}
FIFTH = sensor.HOLD_CYCLES - 3


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def config():
    original = json.loads(CONTROL.read_text())
    joint = json.loads(JOINT.read_text())
    sensor.check(original)
    sensor.check_integrated(joint)
    files = ["mapped.v", "routed.v", "routed.spef", "cells.v"]
    return dict(reference_ps=REFERENCE_PS, uncertainty_ps=UNCERTAINTY_PS,
                period_error_ps=PERIOD_ERROR_PS, half_error_ps=HALF_ERROR_PS,
                hold_cycles=sensor.HOLD_CYCLES, lib_manifest_sha256=digest(MANIFEST),
                control_sha256=digest(CONTROL), integrated_sha256=digest(JOINT),
                sha256={k: original["sha256"][k] for k in files} | {RTL.name: digest(RTL)})


def decode(rise, fall, rise_settle, fall_settle):
    """Assume a settled initial low level, drained high and lock low."""
    for sample, expected, reason in ((rise, CODES, "rise"), (rise_settle, (3,), "rise_settle"),
                                     (fall, (None if rise is None else rise ^ 3,), "fall"),
                                     (fall_settle, (0,), "fall_settle")):
        if sample is None:
            return dict(decision="unresolved", reason=reason, clk_code=None)
        if sample not in expected:
            return dict(decision="fault", reason=reason, clk_code=None)
    return dict(decision="request", reason="matched", clk_code=CODES[rise])


def evaluate(bounds):
    """Check old and new values independently at each reference capture."""
    if (bounds.keys() != set(PINS)
            or any(len(pair) != 2 or any(type(x) is not int or x <= 0 for x in pair)
                   for pair in bounds.values())):
        raise ValueError("invalid or missing tap limits")
    samples = {}
    margins = []
    for cycle in range(FIFTH + 1):
        slacks = []
        for edge in ("rise", "fall"):
            value = 0
            for bit in range(2):
                limit, required = bounds[f"sample{bit}/D:{edge}"]
                old = limit - UNCERTAINTY_PS - cycle * (REFERENCE_PS + PERIOD_ERROR_PS)
                new = cycle * (REFERENCE_PS - PERIOD_ERROR_PS) - required - UNCERTAINTY_PS
                if old >= 0 and new >= 0:
                    raise ValueError("inconsistent setup and hold bounds")
                # At the fifth capture the controller requires the new level.
                slacks.append(new if cycle == FIFTH else max(old, new))
                if max(old, new) < 0:
                    value = None
                elif value is not None and (new >= 0) == (edge == "rise"):
                    value |= 1 << bit
            samples[cycle, edge] = value
        margins.append(min(slacks))
    if margins[0] < 0:
        raise ValueError("hold failure at launch")
    rise, fall = samples[1, "rise"], samples[1, "fall"]
    result = decode(rise, fall, samples[FIFTH, "rise"], samples[FIFTH, "fall"])
    return dict(rise=rise, fall=fall, first_margin_ps=margins[1],
                interior_margin_ps=min(margins[2:FIFTH]), settled_margin_ps=margins[FIFTH],
                **result)


def characterize(endpoints, pulse, io):
    """Compare propagation alone with setup and hold including reference error."""
    if [pin["name"] for pin in endpoints] != PINS:
        raise ValueError("expected a rising and falling row for both taps")
    bounds = {}
    nominal = {"rise": 0, "fall": 0}
    for index, row in enumerate(endpoints):
        early, late, setup, hold = [row[k] for k in ("early_ps", "late_ps", "setup_ps", "hold_ps")]
        if not (0 < early <= late and late - early <= 1):
            raise ValueError("expected one path per transition")
        bounds[row["name"]] = [early - hold, late + setup]
        edge = row["name"].split(":")[1]
        if early <= REFERENCE_PS <= late:
            nominal[edge] = None
        elif nominal[edge] is not None and (late < REFERENCE_PS) == (edge == "rise"):
            nominal[edge] |= 1 << (index // 2)

    floor = pulse["min_period_ps"]
    slack = Decimal(str(pulse["slack_ps"]))
    if (pulse["checks"] != 6 or not 0 < floor <= REFERENCE_PS - 2 * HALF_ERROR_PS
            or floor != math.ceil(REFERENCE_PS + 2 * (UNCERTAINTY_PS - slack))):
        raise ValueError("incomplete or failing clock pulses")
    # The standalone probe changes at the falling edge. Check both short half-cycles.
    short_half = REFERENCE_PS // 2 - HALF_ERROR_PS
    if (short_half < io["probe_min_ps"] or REFERENCE_PS - io["probe_max_ps"] > short_half
            or io["taps_early_ps"] < UNCERTAINTY_PS
            or io["taps_late_ps"] + UNCERTAINTY_PS > REFERENCE_PS - PERIOD_ERROR_PS):
        raise ValueError("standalone probe or tap port timing failed")
    return dict(nominal_rise=nominal["rise"], nominal_fall=nominal["fall"],
                tap_bounds_ps=bounds, **evaluate(bounds))


def require_fields(row, expected, label):
    if any(row[key] != value for key, value in expected.items()):
        raise ValueError(f"{label} disagrees with its inputs")


def check(report):
    require_fields(report, config(), "sensor configuration")
    libs = json.loads(MANIFEST.read_text())["corners"]
    if report["corners"].keys() != libs.keys():
        raise ValueError("wrong sensor library set")
    original = json.loads(CONTROL.read_text())
    joint = json.loads(JOINT.read_text())
    for name, row in report["corners"].items():
        spec = libs[name]
        if row["lib_sha256"] != spec["sha256"] or len(bytes.fromhex(row["sdf_sha256"])) != 32:
            raise ValueError(f"{name} wrong Liberty or SDF hash")
        require_fields(row, characterize(row["endpoints"], row["pulse"], row["io"]), name)
        if spec["anchor"]:
            expected = original["corners"][name[:2]]
            require_fields(row, {k: expected[k] for k in ("endpoints", "pulse", "io")}, name)
            if (row["sdf_sha256"] != original["sha256"][name[:2] + ".sdf"]
                    or original["sha256"][spec["file"]] != spec["control_sha256"]):
                raise ValueError(f"{name} control changed")

        if row["integrated"].keys() != {"0", "5"}:
            raise ValueError(f"{name} missing integrated measurement")
        for derate, data in row["integrated"].items():
            if data["pulse_checks"] != 50 or not 0 < data["pulse_floor_ps"] <= REFERENCE_PS - 2*HALF_ERROR_PS:
                raise ValueError(f"{name} integrated clock checks failed")
            require_fields(data, evaluate(data["tap_bounds_ps"]), name)
            if spec["anchor"]:
                reference = joint["corners"][name[:2]][derate]
                require_fields(data, {k: reference[k] for k in ("controller", "tap_bounds_ps")}, name)
                if data["pulse_floor_ps"] != reference["sensor"]["pulse_min_period_ps"]:
                    raise ValueError(f"{name} integrated pulse floor changed")
            controller = data["controller"]
            if min(controller["setup_ps"], controller["hold_ps"]) < 0 and spec["in_range"]:
                raise ValueError(f"{name} integrated controller timing failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="?", default=HERE / "results.json")
    args = parser.parse_args()
    report = json.loads(args.results.read_text())
    check(report)
    for name, row in report["corners"].items():
        print(f"{name} {row['decision']} {row['clk_code'] or row['reason']} "
              f"first {row['first_margin_ps']:+d} ps fifth {row['settled_margin_ps']:+d} ps")
