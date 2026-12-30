#!/usr/bin/env python3
"""Check the measured first capture of both probe transitions at all four taps."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
from sensor.check import HALF_ERROR_PS, PERIOD_ERROR_PS, REFERENCE_PS, UNCERTAINTY_PS

MANIFEST = HERE.parent / "lib/manifest.json"
HOLD_CYCLES = 13
CORE_UM = {"pvt_sensor_wave.v": 45, "short.v": 45, "mixed.v": 55, "mixed_r3.v": 55}
TAPS = [f"sample{i}" for i in range(4)]
PINS = [f"{tap}/D:{edge}" for tap in TAPS for edge in ("rise", "fall")]


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def config():
    return dict(reference_ps=REFERENCE_PS, period_error_ps=PERIOD_ERROR_PS,
                half_error_ps=HALF_ERROR_PS, uncertainty_ps=UNCERTAINTY_PS,
                hold_cycles=HOLD_CYCLES, lib_manifest_sha256=digest(MANIFEST))


def evaluate(endpoints, pulse_floor):
    """Require the same first capture on each edge under the reference guards."""
    if [r["name"] for r in endpoints] != PINS:
        raise ValueError("need one rising and falling path at each tap")
    if not 0 < pulse_floor <= REFERENCE_PS - 2 * HALF_ERROR_PS:
        raise ValueError("reference violates clock pulse width")
    short = REFERENCE_PS - PERIOD_ERROR_PS
    long = REFERENCE_PS + PERIOD_ERROR_PS
    captures = {}
    bounds = {}
    margins = []
    for row in endpoints:
        pin = row["name"]
        tap = pin.split("/")[0]
        values = [row[k] for k in ("early_ps", "late_ps", "setup_ps", "hold_ps")]
        early, late, setup, hold = values
        if not all(type(x) is int for x in values) or not 0 < early <= late:
            raise ValueError(f"{pin} invalid endpoint timing")
        bounds[pin] = [early - hold, late + setup]
        required = late + setup + UNCERTAINTY_PS
        k = (required + short - 1) // short
        # Charge the full reference error on every interval up to the
        # current setup aperture and the preceding hold aperture.
        old = early - hold - UNCERTAINTY_PS - (k - 1) * long
        new = k * short - required
        if not 1 <= k <= HOLD_CYCLES - 3:
            raise ValueError(f"{pin} cannot settle in the observation window")
        if old < 0:
            raise ValueError(f"{pin} crosses the aperture at capture {k-1} ({old} ps)")
        if captures.setdefault(tap, k) != k:
            raise ValueError(f"{tap} rise and fall indices disagree")
        margins.extend(((old, early, pin, "hold"), (new, late, pin, "setup")))
    cycles = [captures[tap] for tap in TAPS]
    if cycles != sorted(cycles):
        raise ValueError("tap order reversed")
    # Scale only the arrival relative to the local capture clock. One
    # percent of an integer ps is exactly 10 fs. Preserve signed slack.
    margin, _, pin, sense = min(margins)
    stress, stress_pin, stress_sense = min((m * 1000 - t * 10, p, s) for m, t, p, s in margins)
    return dict(capture_cycles=cycles, tap_bounds_ps=bounds, guarded_margin_ps=margin,
                limiting=[pin, sense], margin_1pct_fs=stress,
                limiting_1pct=[stress_pin, stress_sense],
                max_shift_ppm=min(m * 1000000 // t for m, t, _, _ in margins))


def characterize(endpoints, pulse, io):
    """Include both clock widths and the bench's falling-edge probe drive."""
    slack = Decimal(str(pulse["slack_ps"]))
    floor = math.ceil(REFERENCE_PS + 2 * (UNCERTAINTY_PS - slack))
    clocks = {f"{name}/CLK" for name in ["launch", *TAPS]}
    if (pulse["checks"] != 2 * len(clocks) or pulse["min_period_ps"] != floor
            or pulse["limiting_pin"] not in clocks or pulse["polarity"] not in ("high", "low")
            or abs(pulse["actual_ps"] - pulse["required_ps"] - float(slack)) > 0.05):
        raise ValueError("incomplete or inconsistent pulse checks")
    short_half = REFERENCE_PS // 2 - HALF_ERROR_PS
    if (io["probe_min_ps"] > short_half or REFERENCE_PS - io["probe_max_ps"] > short_half
            or io["taps_early_ps"] < UNCERTAINTY_PS
            or io["taps_late_ps"] + UNCERTAINTY_PS > REFERENCE_PS - PERIOD_ERROR_PS):
        raise ValueError("standalone probe or taps miss the reference interface budget")
    return evaluate(endpoints, floor)


def check(report):
    libs = json.loads(MANIFEST.read_text())["corners"]
    if (any(report[k] != v for k, v in config().items())
            or report["corners"].keys() != libs.keys()):
        raise ValueError("unexpected sensor clock, protocol or library set")
    hashes = report["sha256"]
    proof = report["proof"]
    source = report["source"]
    if (source not in CORE_UM or report["core_um"] != CORE_UM[source]
            or digest(HERE / source) != hashes["mapped.v"]
            or not proof["routed"] or not proof["equivalent"] or proof["top"] != report["top"]
            or proof["registers"] != 5 or report["clock_sinks"] != 5 or proof["output_bits"] != 4
            or proof["base_sha256"] != hashes["mapped.v"] or proof["edited_sha256"] != hashes["routed.v"]
            or proof["cells_sha256"] != libs["tt_025C_1v80"]["control_sha256"]):
        raise ValueError("unexpected source, proof or register inventory")
    for path in (HERE / "measure.tcl", ROOT / "scripts/measure.tcl", ROOT / "gate/export.tcl"):
        key = str(path.relative_to(ROOT)) if path.name == "measure.tcl" else path.name
        if digest(path) != hashes[key]:
            raise ValueError(f"changed timing script {key}")
    inventory = Counter(re.findall(r"^\s*(sky130_fd_sc_hd__\w+)\s+", (HERE / source).read_text(), re.M))
    if inventory != report["mapped_cells"]:
        raise ValueError("mapped inventory differs from structural source")
    cells = sum(inventory.values()) + report["clock_buffers"] + report["clock_dummy_loads"]
    for name, row in report["corners"].items():
        spec = libs[name]
        if (row["in_range"] != spec["in_range"] or row["lib_sha256"] != spec["sha256"]
                or hashes[spec["file"]] != spec["sha256"]):
            raise ValueError(f"{name}: wrong library")
        ann = row["annotation"]
        if (ann["flops"] != 5 or ann["cell_arcs"] + len(ann.get("omitted_open_outputs", [])) != cells
                or ann["conditional_arcs"] or ann["wires"] != cells + 5
                or ann["sdf_sha256"] != row["sdf_sha256"] or len(bytes.fromhex(row["sdf_sha256"])) != 32):
            raise ValueError(f"{name}: gate coverage mismatch")
        expected = characterize(row["endpoints"], row["pulse"], row["io"])
        if any(row[k] != v for k, v in expected.items()):
            raise ValueError(f"{name}: inconsistent capture or margin")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, nargs="?", default=HERE / "bounds.json")
    args = parser.parse_args()
    try:
        report = json.loads(args.results.read_text())
        check(report)
        for name, row in report["corners"].items():
            print(f"{name} {row['capture_cycles']} {row['guarded_margin_ps']:+d} ps"
                  f" 1% {row['margin_1pct_fs'] / 1000:+.2f} ps")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
