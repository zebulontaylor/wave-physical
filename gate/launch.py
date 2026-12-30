#!/usr/bin/env python3
"""Check the stream bench's input setup and hold at each routed launch clock."""

import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "gate"), str(ROOT.parent / "wave-eda")]
from calibration.divider import error
from gate import trial
from gate.check import clock_insertions, read
from timing.window import integer

# The last entry of each OpenSTA triplet is the MAXIMUM value used in VCS.
TRIPLET = r" \([-0-9.]+:[-0-9.]+:(-?\d+\.\d{6})\)"
EDGES = ("posedge", "negedge")


def requirements(raw, launches):
    """Read wire delays and the four signed D checks for each input flop in fs."""
    checks = {}
    for section in raw.split("\n (CELL\n")[1:]:
        match = re.search(r"\(INSTANCE (\w+)\)", section)
        if not match or match[1] not in launches:
            continue
        pin = match[1]
        rows = re.findall(r"\((SETUP|HOLD) \((posedge|negedge) D\) \(posedge CLK\)"
                          + TRIPLET + r"\)", section)
        limits = {(k, e): int(v.replace(".", "")) for k, e, v in rows}
        if pin in checks or len(rows) != 4 or len(limits) != 4:
            raise ValueError(f"expected both D edges for setup and hold at {pin}")
        checks[pin] = limits
    for pin, rise, fall in re.findall(r"\(INTERCONNECT \S+ (\w+)/D" + TRIPLET * 2 + r"\)", raw):
        if pin in checks:
            for edge, value in zip(EDGES, (rise, fall)):
                delay = int(value.replace(".", ""))
                if delay < 0 or ("wire", edge) in checks[pin]:
                    raise ValueError(f"invalid input wire at {pin}")
                checks[pin]["wire", edge] = delay
    if set(checks) != set(launches) or any(len(row) != 6 for row in checks.values()):
        raise ValueError("incomplete launch wire or timing checks")
    return checks


def margins(checks, clocks, capture_zero, period_ps, uncertainty_ps, jitter_ps, drift_ppm):
    """Check consecutive drives spaced half a period after capture bit zero."""
    integer(period_ps, "period", 2)
    integer(uncertainty_ps, "uncertainty", 0)
    integer(jitter_ps, "jitter", 0)
    integer(drift_ppm, "drift", 0)
    if period_ps % 2 or drift_ppm >= 1_000_000 or not checks:
        raise ValueError("need an even period in ps, drift below 1e6 ppm and launch pins")
    half = period_ps // 2
    # Hold uses the earliest next drive. Setup uses the latest previous drive
    # and the shortest full cycle, allowing the two errors to add.
    half_error = error(half, jitter_ps, drift_ppm)
    before = 1000 * (half - half_error - error(period_ps, jitter_ps, drift_ppm))
    after = 1000 * (half - half_error)
    pins = []
    for pin, row in checks.items():
        skew = clocks[pin] - clocks[capture_zero]
        for edge in EDGES:
            wire = row["wire", edge]
            setup = max(0, 1000 * uncertainty_ps + row["SETUP", edge])
            hold = max(0, 1000 * uncertainty_ps + row["HOLD", edge])
            pins.append(dict(pin=pin + "/D", edge=edge, skew_fs=skew, wire_fs=wire,
                             setup_slack_fs=before + skew - wire - setup,
                             hold_slack_fs=after - skew + wire - hold))
    worst = {k: min(pins, key=lambda p: p[k + "_slack_fs"]) for k in ("setup", "hold")}
    return dict(period_ps=period_ps, launch_bits=len(checks), checked_edges=len(pins),
                uncertainty_ps=uncertainty_ps, jitter_ps=jitter_ps, drift_ppm=drift_ppm,
                worst=worst, passed=all(p[k + "_slack_fs"] > 0 for k, p in worst.items()))


def load(folder, tag):
    """Validate the raw and exported SDF once for a sweep over candidate periods."""
    manifest = read(folder / "manifest.json")
    for name in ("cells.v", "routed.v", "timing.json", "gate_tb.sv"):
        if trial.digest(folder / name) != manifest["sha256"][name]:
            raise ValueError(f"{name} differs from the gate export")
    if tag not in ("tt", "ff", "ss"):
        raise ValueError("expected tt, ff or ss")
    cells, interface = trial.checked_interface(folder, manifest)
    if "custom" in manifest:
        trial.custom.saved(folder, manifest)
    launches, captures = interface["launches"], interface["captures"]
    if launches != manifest["launches"] or captures != manifest["captures"]:
        raise ValueError("launch or capture order differs from the gate export")
    coverage = manifest["annotation"][tag]
    raw = folder / tag / "raw.sdf"
    exported = folder / f"{tag}.sdf"
    if (trial.digest(raw) != coverage["raw_sdf_sha256"]
            or trial.digest(exported) != coverage["sdf_sha256"]):
        raise ValueError(f"{tag} SDF differs from the gate export")
    text = raw.read_text()
    sdf, _ = trial.delays(text, cells, captures, (folder / "cells.v").read_text())
    if sdf != exported.read_text():
        raise ValueError(f"{tag} raw and propagation SDF disagree")
    clocks = clock_insertions(sdf, [*launches, captures[0]])
    uncertainty = read(folder / "timing.json")["uncertainty_ps"]
    return requirements(text, launches), clocks, captures[0], uncertainty, coverage


def report(folder, tag, period_ps, jitter_ps=5, drift_ppm=1000):
    checks, clocks, capture, uncertainty, coverage = load(folder, tag)
    result = margins(checks, clocks, capture, period_ps, uncertainty, jitter_ps, drift_ppm)
    return dict(result, corner=tag, raw_sdf_sha256=coverage["raw_sdf_sha256"],
                sdf_sha256=coverage["sdf_sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path, help="gate/trial.py export directory")
    parser.add_argument("corner", choices=("tt", "ff", "ss"))
    parser.add_argument("period_ps", type=int)
    parser.add_argument("--jitter-ps", type=int, default=5)
    parser.add_argument("--drift-ppm", type=int, default=1000)
    args = parser.parse_args()
    try:
        result = report(args.export, args.corner, args.period_ps, args.jitter_ps, args.drift_ppm)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    print(json.dumps(result, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
