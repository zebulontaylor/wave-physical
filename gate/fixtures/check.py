#!/usr/bin/env python3
"""Check every transition and capture in the VCS replay fixtures."""

import argparse
from itertools import zip_longest
from pathlib import Path

# Include the first X-to-0 transition and the end of the observation interval.
EXPECTED = {
    "pulse": """D 2000 0
C 64000 0 0
D 70000 1
C 128000 1 1
E 160000""",
    "delay": """D 135000 0
D 327000 1
C 336000 0 1
D 391000 0
C 400000 1 0
D 455000 1
C 464000 2 1
C 528000 3 1
D 583000 0
C 592000 4 0
D 647000 1
C 656000 5 1
E 688000""",
}


def check(case, text):
    rows = zip_longest(EXPECTED[case].splitlines(), text.splitlines())
    for number, (expected, actual) in enumerate(rows, 1):
        if actual != expected:
            raise ValueError(f"{case} line {number}: expected {expected!r}, got {actual!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path)
    args = parser.parse_args()
    for case in EXPECTED:
        try:
            check(case, (args.logs / f"{case}_events.log").read_text())
        except (OSError, ValueError) as error:
            raise SystemExit(str(error)) from error
        print(f"PASS {case} transitions and captures")


if __name__ == "__main__":
    main()
