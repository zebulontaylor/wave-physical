#!/usr/bin/env python3
"""Recompute both sensor polarities and the safe reference range from routed timing."""

import argparse
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "delay_sensor_wave.v"
CORNERS = ("tt_025C_1v80", "ff_n40C_1v95", "ss_n40C_1v40")
REFERENCE_PS = 10000
UNCERTAINTY_PS = 20
HOLD_CYCLES = 8
PERIOD_ERROR_PS = 15
HALF_ERROR_PS = 10
EXPECTED_CODES = {"tt": 1, "ff": 3, "ss": 0}


def classify(endpoints, pulse_min_period_ps, period=REFERENCE_PS):
    """Use the matching directional setup and signed hold for each tap."""
    bounds = {}
    for row in endpoints:
        values = [row[k] for k in ("early_ps", "late_ps", "setup_ps", "hold_ps")]
        early, late, setup, hold = values
        if not all(type(v) is int for v in values) or not 0 < early <= late:
            raise ValueError("invalid tap timing")
        if row["name"] in bounds:
            raise ValueError("duplicate tap timing")
        bounds[row["name"]] = early - hold, late + setup
    return sample_edges(bounds, pulse_min_period_ps, period)


def sample_edges(bounds, pulse_min_period_ps, period=REFERENCE_PS):
    """Find the first capture of each transition, including after the readout."""
    taps = [f"sample{i}/D" for i in range(2)]
    expected = {f"{tap}:{edge}" for tap in taps for edge in ("rise", "fall")}
    if bounds.keys() != expected:
        raise ValueError("need both rise and fall timing for each tap")
    if not 0 < pulse_min_period_ps <= period:
        raise ValueError("reference violates clock pulse width")

    lower = pulse_min_period_ps
    upper = None
    capture = {}
    margins = []
    for pin, (early_hold, late_setup) in bounds.items():
        required = late_setup + UNCERTAINTY_PS
        limit = early_hold - UNCERTAINTY_PS
        # If the edge at k sees the new value, k-1 must still see the old
        # value. These two edges bound every aperture for this transition.
        k = (required + period - 1) // period
        tap, _ = pin.split(":")
        if k < 1 or limit < (k - 1) * period:
            raise ValueError(f"{pin} crosses a sampling aperture")
        if capture.setdefault(tap, k) != k:
            raise ValueError(f"{tap} rise and fall disagree")
        lower = max(lower, (required + k - 1) // k)
        if k > 1:
            bound = limit // (k - 1)
            upper = bound if upper is None else min(upper, bound)
        margins.extend((k * period - required, limit - (k - 1) * period))

    cycles = [capture[name] for name in taps]
    # The controller changes probe, the sensor launches one edge later,
    # and the controller registers and checks settled taps on separate edges.
    if max(cycles) + 3 > HOLD_CYCLES:
        raise ValueError("probe reverses before the settled value can be checked")
    if cycles[0] > cycles[1]:
        raise ValueError("far tap changed before the near tap")
    code = sum(1 << i for i, n in enumerate(cycles) if n == 1)
    return dict(code=code, capture_cycles=cycles, min_reference_ps=lower,
                max_reference_ps=upper, margin_ps=min(margins),
                pulse_min_period_ps=pulse_min_period_ps)


def check(report):
    """Validate the saved sensor report using only Python and the structural source."""
    hashes = report["sha256"]
    if not hashes[SOURCE.name] == hashes["mapped.v"] == sha256(SOURCE.read_bytes()).hexdigest():
        raise ValueError("sensor source or retained chain changed")
    if (report["reference_ps"], report["uncertainty_ps"], report["hold_cycles"]) != (
            REFERENCE_PS, UNCERTAINTY_PS, HOLD_CYCLES):
        raise ValueError("sensor measurement protocol changed")
    if (report["clock_sinks"], report["delay_cells"], report["inverters"]) != (3, 21, 4):
        raise ValueError("unexpected sensor cell inventory")
    arcs = 28 + report["clock_buffers"] + report["clock_dummy_loads"]
    timing = dict(uncertainty_ps=UNCERTAINTY_PS, corners=[])
    if set(report["corners"]) != {c[:2] for c in CORNERS}:
        raise ValueError("incomplete sensor corner set")
    for name in CORNERS:
        tag = name[:2]
        row = report["corners"][tag]
        ann = report["annotation"][tag]
        if not (ann["flops"] == 3 and ann["cell_arcs"] == arcs and ann["wires"] == arcs + 3
                and ann["sdf_sha256"] == hashes[tag + ".sdf"]):
            raise ValueError(f"{tag} annotation mismatch")
        pulse = row["pulse"]
        slack = Decimal(str(pulse["slack_ps"]))
        floor = math.ceil(REFERENCE_PS + 2 * (UNCERTAINTY_PS - slack))
        if (pulse["checks"] != 6 or pulse["min_period_ps"] != floor
                or row["slew_or_cap_violations"] is not False):
            raise ValueError(f"{tag} pulse or electrical check failed")
        for key, value in classify(row["endpoints"], floor).items():
            if row[key] != value:
                raise ValueError(f"{tag} inconsistent {key}")
        # Restore the timing exporter’s field order if an archive sorted its JSON.
        endpoints = [{k: pin[k] for k in ("name", "early_ps", "late_ps", "setup_ps", "hold_ps")}
                     for pin in row["endpoints"]]
        internal = [{k: pin[k] for k in ("name", "early_ps", "late_ps", "guard_ps")}
                    for pin in row["internal"]]
        timing["corners"].append(dict(name=name, endpoints=endpoints, internal=internal))
    data = (json.dumps(timing, indent=2) + "\n").encode()
    if sha256(data).hexdigest() != hashes["timing.json"]:
        raise ValueError("routed timing changed")
    if {tag: r["code"] for tag, r in report["corners"].items()} != EXPECTED_CODES:
        raise ValueError("monitor readings disagree with the preset order")


def guarded_reading(bounds, pulse_floor):
    """Preserve each capture index under the reference period and width bounds."""
    if pulse_floor > REFERENCE_PS - 2 * HALF_ERROR_PS:
        raise ValueError("reference half-cycle is too short")
    readings = [sample_edges(bounds, pulse_floor, REFERENCE_PS + delta)
                for delta in (0, -PERIOD_ERROR_PS, PERIOD_ERROR_PS)]
    result = readings[0]
    if any(r["capture_cycles"] != result["capture_cycles"] for r in readings):
        raise ValueError("reference variation changes the sensor reading")
    return dict(result, guarded_margin_ps=min(r["margin_ps"] for r in readings))


def check_integrated(report):
    """Verify the supplemental route and its guarded clock and sensor limits."""
    for path in (SOURCE, HERE / "monitor_control_wave.v",
                 HERE.parents[1] / "wave-array/calibration/wave_clock.sv"):
        if sha256(path.read_bytes()).hexdigest() != report["sha256"][path.name]:
            raise ValueError(f"{path.name} changed after joint routing")
    config = (report["reference_ps"], report["uncertainty_ps"], report["period_error_ps"],
              report["half_error_ps"], report["clock_sinks"], report["one_cycle_endpoints"])
    if config != (REFERENCE_PS, UNCERTAINTY_PS, PERIOD_ERROR_PS, HALF_ERROR_PS, 25, 21):
        raise ValueError("joint route clock or coverage changed")
    if report["corners"].keys() != EXPECTED_CODES.keys():
        raise ValueError("missing joint corner")
    for tag, cases in report["corners"].items():
        if cases.keys() != {"0", "5"}:
            raise ValueError("expected nominal and 5% delay derates")
        for row in cases.values():
            sensor = row["sensor"]
            if (sensor["code"] != EXPECTED_CODES[tag] or row["pulse_checks"] != 50
                    or guarded_reading(row["tap_bounds_ps"], sensor["pulse_min_period_ps"]) != sensor):
                raise ValueError(f"{tag} sensor or clock pulse mismatch")
            for group in ("controller", "probe", "taps"):
                for limit in ("setup_ps", "hold_ps"):
                    if not 0 <= row["controller"][limit] <= row[group][limit]:
                        raise ValueError(f"{tag} inconsistent {group} {limit}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    args = parser.parse_args()
    try:
        report = json.loads(args.results.read_text())
        check(report)
        for tag, row in report["corners"].items():
            high = row["max_reference_ps"] or "unbounded"
            print(f"{tag} taps={row['code']:02b} captures={row['capture_cycles']} "
                  f"reference={row['min_reference_ps']}..{high} ps margin={row['margin_ps']} ps")
    except (OSError, KeyError, ValueError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
