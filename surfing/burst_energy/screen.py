"""Compare identical six-slot burst-clock fixtures before and after the spine edit."""

import json
import os
import subprocess
from argparse import ArgumentParser
from pathlib import Path

from surfing.burst_clock import bench
from surfing.burst_energy.adapter import Gate, patch
from surfing.burst_energy.audit import SCHEDULE, collect, compare, schedule
from surfing.compact import launch
from surfing.reference import hd


def deck(gate, select_ff=SCHEDULE.trim.select):
    original = bench.deck(schedule(select_ff))
    # Keep the same DC guesses and solver in both branches.
    body = original.replace(".option scale=1u klu", ".option scale=1u sparse").replace(
        ".control",
        ".save v(pin_xsp1_a)\n.nodeset v(burst_lq)=0 v(burst_lqn)=1.8 v(select)=0 v(clk)=0\n.control",
    )
    return patch(body, gate) if gate else body


def simulate(path, source):
    path.mkdir(parents=True, exist_ok=False)
    hd.stage(path, "tt")
    (path / "latch.spice").write_text(launch.latch())
    (path / "run.sp").write_text(source)
    with (path / "run.log").open("w") as log:
        subprocess.run(
            ["ngspice", "-n", "-b", "-r", "trace.raw", "run.sp"],
            cwd=path,
            env=dict(os.environ, OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1"),
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )


if __name__ == "__main__":
    p = ArgumentParser(description=__doc__)
    p.add_argument("dest", type=Path)
    p.add_argument("--simulate", action="store_true")
    p.add_argument("--output", type=Path)
    p.add_argument("--select-ff", type=float, default=SCHEDULE.trim.select)
    args = p.parse_args()
    output = args.output or args.dest
    data = {}
    for case, gate in (("original", None), ("gated", Gate())):
        body = deck(gate, args.select_ff)
        if args.simulate:
            simulate(args.dest / case, body)
        data[case] = collect(args.dest / case, body, output, gate is not None)
    result = compare(output, data, select_ff=args.select_ff)
    (output / "screen.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["cases"]["gated"]["permit_margin_ps"], result["fixture_change_pj"])
