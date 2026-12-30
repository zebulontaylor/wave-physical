"""Check the archived strobe timing contract without OpenROAD or a PDK."""

import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CORNERS = ("tt", "ff", "ss")
PORTS = ("launch", "capture")
EDGES = ("rise", "fall")
SOURCES = ("wave_strobe.v", "route.tcl", "measure.tcl", "sink.v")


def source_widths(row):
    """Translate receiver widths back to the common source's duty cycle."""
    high = low = 0
    for port in PORTS:
        stretch = row[f"{port}_fall_ps"] - row[f"{port}_rise_ps"]
        high = max(high, row[f"{port}_min_high_ps"] - stretch)
        low = max(low, row[f"{port}_min_low_ps"] + stretch)
    return high, low


def check(report):
    if report["top"] != "wave_strobe" or report["input_slew_ps"] != 100 or report["load_ff"] != 10:
        raise ValueError("unexpected strobe or load model")
    if (report["area_um2"] <= 0 or report["cells"] != 20 or
            report["route"] != {"routed": 1, "drc": 0, "antenna": 0}):
        raise ValueError("invalid route")
    if report["sha256"]["mapped.v"] != report["sha256"]["wave_strobe.v"]:
        raise ValueError("mapped netlist differs from source")
    if set(report["corners"]) != set(CORNERS):
        raise ValueError("expected TT, FF and SS")
    for corner, result in report["corners"].items():
        rows = result["codes"]
        if len(rows) != 8 or result["slew_or_cap_violations"] != 0:
            raise ValueError(f"{corner}: missing codes or electrical violations")
        if (result["unannotated_drivers"] or result["partially_annotated_drivers"] or
                result["annotation"] != dict(cell_arcs=27, conditional_arcs=0, wires=36, flops=0)):
            raise ValueError(f"{corner}: incomplete extraction")
        for code, row in enumerate(rows):
            if row["code"] != code or any(type(v) is not int for v in row.values()):
                raise ValueError(f"{corner}: invalid code or units")
            if row["phase_ps"] != row["capture_rise_ps"] - row["launch_rise_ps"]:
                raise ValueError(f"{corner} code {code}: phase mismatch")
            if source_widths(row) != (row["min_high_ps"], row["min_low_ps"]):
                raise ValueError(f"{corner} code {code}: duty mismatch")
            for port in PORTS:
                for edge in EDGES:
                    for suffix in ("_ps", "_slew_ps"):
                        key = f"{port}_{edge}{suffix}"
                        if row[key] <= 0 or (port == "launch" and row[key] != rows[0][key]):
                            raise ValueError(f"{corner} code {code}: invalid {key}")
                if min(row[f"{port}_min_high_ps"], row[f"{port}_min_low_ps"]) <= 0:
                    raise ValueError(f"{corner} code {code}: missing width check")
            if code and any(row[f"capture_{edge}_ps"] <= rows[code - 1][f"capture_{edge}_ps"]
                            for edge in EDGES):
                raise ValueError(f"{corner} code {code}: unordered capture delay")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, nargs="?", default=HERE / "results.json")
    args = parser.parse_args()
    report = json.loads(args.report.read_text())
    check(report)
    for name, expected in report["sha256"].items():
        file = HERE / name if name in SOURCES else args.report.parent / name
        if (name in SOURCES or file.exists()) and hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f"changed {file}")
    for tag, result in report["corners"].items():
        print(tag, "phase (ps)", *(r["phase_ps"] for r in result["codes"]))


if __name__ == "__main__":
    main()
