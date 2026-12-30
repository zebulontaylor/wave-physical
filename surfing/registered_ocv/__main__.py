"""Stress one passing routed TT schedule or replay archived local variation checks."""

import argparse
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys

from surfing.compile_ocv import __main__ as runner
from . import CASES, audit, digest, inputs, nominal, read


def execute(root, dest, graph, route, review):
    baseline = nominal(root)
    g = inputs(graph, baseline)
    frozen = root / "holdout/results.json"
    before = digest(frozen)
    words = list(zip(baseline["source"]["words"], baseline["expected"], strict=True))[
        : baseline["useful"]
    ]
    report = runner.run(g, words, route, baseline, dest, [1], 25, review, balance=True)
    if digest(frozen) != before or baseline != nominal(root):
        raise ValueError("nominal inputs changed during variation sweep")
    report["frozen_sha256"] = before
    if review:
        if read(dest / "summary.json") != json.loads(json.dumps(report)):
            raise ValueError("remeasured report changed")
    else:
        runner.save(dest / "summary.json", report)
    pins = dest / "pins"
    pins.mkdir(exist_ok=True)
    for name, _, _ in CASES:
        src = dest / f"{name}_h{baseline['high_ps']}" / "pins.json"
        save = pins / (name + ".json")
        if src.exists():
            if review:
                if digest(src) != digest(save):
                    raise ValueError("remeasured pin events changed")
            else:
                copyfile(src, save)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registered", type=Path, help="passing automatic registered run")
    parser.add_argument("work", type=Path, help="variation scratch or archived summary and pins")
    parser.add_argument("--graph", type=Path)
    parser.add_argument("--route", type=Path)
    parser.add_argument(
        "--measure-only", action="store_true", help="recheck raw transients and device readbacks"
    )
    args = parser.parse_args()
    if bool(args.graph) != bool(args.route) or args.measure_only and not args.route:
        parser.error("supply both --graph and --route for simulation or remeasurement")
    if args.route:
        os.nice(max(0, 16 - os.nice(0)))
        execute(args.registered, args.work, args.graph, args.route, args.measure_only)
    result = audit(args.registered, args.work)
    print(json.dumps(result, indent=2, allow_nan=False))
    return int(not result["passed"])


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        OSError,
        EOFError,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        subprocess.CalledProcessError,
    ) as err:
        print(f"ERROR {err}", file=sys.stderr)
        raise SystemExit(2) from err
