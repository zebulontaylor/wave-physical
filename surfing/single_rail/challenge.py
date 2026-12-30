"""Replay the zero, maximum and repeated dot products without changing timing."""

import argparse
from pathlib import Path

from .__main__ import burst, read, stimuli
from .evidence import inventory


def challenge(variant, trial, measure_only=False, *, holdout=False):
    report = read(trial / "results.json")
    route, parts = inventory(variant)
    if report["route"] != route or parts != report["parts"]:
        raise ValueError("the challenge must use the qualified route")
    if report["verdict"] != "pass" or not report["fresh"]["fixed_read"]:
        raise ValueError("expected a passing fixed-read holdout")
    timing = report["schedule"]
    delay = report["training"]["read_ps"]
    if timing != read(trial / "schedule.json") or delay != report["fresh"]["read_ps"]:
        raise ValueError("the read delay or timing changed")
    rows = stimuli()["holdout" if holdout else "train"]
    return burst(variant, timing, trial / ("holdout" if holdout else "challenge"), rows, delay,
                 report["fresh"]["step_ps"], measure_only)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("variant", type=Path)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--measure-only", action="store_true")
    parser.add_argument("--holdout", action="store_true",
                        help="use the separate six words in dot4_wave_holdout.hex")
    args = parser.parse_args()
    result = challenge(args.variant, args.trial, args.measure_only, holdout=args.holdout)
    print(result["verdict"], result["errors"], result["observed_words"])
    raise SystemExit(int(result["verdict"] != "pass"))
