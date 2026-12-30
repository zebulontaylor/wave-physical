"""Run the voltage pilot, matched holdouts or the original-rate control."""

import argparse
import json
import os
from pathlib import Path

from .trial import run, setting


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("graph", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("case", choices=("pilot", "low", "control", "fast"))
    parser.add_argument("--measure-only", action="store_true")
    args = parser.parse_args()
    os.nice(max(0, 15-os.nice(0)))
    pilot = json.loads((args.root/"pilot/results.json").read_text()) if args.case == "low" else None
    result = run(args.root/args.case, json.loads(args.graph.read_text()), *setting(args.case, pilot),
                 reuse=args.measure_only)
    raise SystemExit(int(result["verdict"] != "pass"))
