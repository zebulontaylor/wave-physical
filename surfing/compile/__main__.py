"""Simulate one burst through a generated SKY130 pulse datapath."""

import argparse
import json
from math import isfinite
from pathlib import Path
import subprocess
import sys

from surfing.extracted.run import simulate, stage

from .check import measure
from .emit import PERIOD_PS, design, layout, metadata, profile_options, vectors


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("graph", type=Path)
    p.add_argument("vectors", type=Path)
    p.add_argument("--out", type=Path, required=True, help="new scratch directory")
    p.add_argument("--corner", choices=PERIOD_PS, default="tt")
    p.add_argument("--read", type=float, help="fixed receiver delay in ps from each launch")
    p.add_argument("--period", type=int, help="override the corner's period in ps")
    p.add_argument("--high-ps", type=int, help="clock high width at half supply (default 50%%)")
    p.add_argument("--offset-ps", type=int, default=70, help="data ramp center relative to root")
    p.add_argument("--tail-cycles", type=int, default=5, help="minimum periods after last launch")
    p.add_argument("--step", type=int, help="reduce maximum step in ps")
    profile_options(p)
    p.add_argument("--fast-plan", type=Path, help="use a gate assignment from compile.fast_search")
    wire = p.add_mutually_exclusive_group()
    wire.add_argument("--route", type=Path, help="matching route for explicit coupled SPEF replay")
    wire.add_argument("--placement", type=Path, help="compiler preflight directory for estimated wire RC")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--stage", action="store_true", help="write the deck without simulating")
    mode.add_argument("--measure-only", action="store_true", help="check a matching run")
    a = p.parse_args()
    if a.read is not None and not (isfinite(a.read) and a.read > 0):
        p.error("--read must be a positive finite delay")
    g = json.loads(a.graph.read_text())
    from .fast import load
    selection = load(a.fast_plan, g) if a.fast_plan else None
    d = layout(design(g, vectors(a.vectors), a.corner, period=a.period, step=a.step,
                      folded=not a.tight, weak=a.weak, high_ps=a.high_ps, offset_ps=a.offset_ps,
                      tail_cycles=a.tail_cycles, selection=selection), a.route, placement=a.placement)
    dest = a.out
    if not a.measure_only:
        stage(d, dest)
        save(dest/"meta.json", metadata(d))
        if a.stage:
            print(dest/"run.sp")
            return 0
        simulate(dest)
    diagnostics = {}
    result = measure(d, dest, a.read, diagnostics)
    meta = metadata(d)
    meta.update(samples=result["samples"], samples_sha256=result["samples_sha256"])
    if a.measure_only and (dest/"meta.json").exists():
        old = json.loads((dest/"meta.json").read_text())
        if old != meta and old != metadata(d):
            raise ValueError("metadata does not match this simulation")
    report = dest/"results.json"
    if a.measure_only and report.exists():
        if json.loads(report.read_text()) != json.loads(json.dumps(result)):
            raise ValueError("remeasurement differs from the saved report")
    else:
        save(dest/"meta.json", meta)
        save(report, result)
    save(dest/"diagnostics.json", dict(diagnostics, samples_sha256=result["samples_sha256"]))
    print(result["verdict"].upper(), dict(result["errors"]), "read", result["read_ps"], "ps", report)
    return int(result["verdict"] != "pass")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, EOFError, KeyError, ValueError, TypeError, RuntimeError,
            subprocess.CalledProcessError) as err:
        print(f"ERROR {err}", file=sys.stderr)
        raise SystemExit(2) from err
