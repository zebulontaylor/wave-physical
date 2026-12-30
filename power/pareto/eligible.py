"""Find shared TT periods for a fixed-phase three-wave tile and a deeper cut."""

import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT.parent / "wave-eda"))
from variation.pareto import sweep


def candidates():
    data = sweep.check()
    for row in data["rows"]:
        if (row["corner"] != "tt" or row["guard_ppm"] or row["grid_ps"] != 1
                or row["phase_mode"] != "fixed"):
            continue
        layout = data["layouts"][row["design"]]
        if layout["top"] == "tiledcompact_wave" and row["k"] == 3:
            yield row
        if layout["top"] == "tiledcompact_pipe" and row["k"] in (3, 4):
            yield row


def intervals(row):
    if row["period_ps"] is None:
        return []
    return row.get("intervals_ps", [(row["period_ps"], row["max_period_ps"])])


def first_common(wave, pipe):
    for lo, hi in intervals(wave):
        for a, b in intervals(pipe):
            if all(limit is None or max(lo, a) <= limit for limit in (hi, b)):
                return max(lo, a)
    return None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--all", action="store_true", help="include rejected wave layouts")
    args = parser.parse_args()
    rows = list(candidates())
    pipes = [r for r in rows if r["family"] == "registered"]
    matches = 0
    for wave in (r for r in rows if r["family"] == "wave"):
        if args.all and not intervals(wave):
            print(wave["design"], "rejected", wave["reason"])
        for pipe in pipes:
            point = first_common(wave, pipe)
            if point is not None:
                matches += 1
                print(wave["design"], pipe["design"], point, "ps")
    print(matches, "shared TT ranges before gate simulation")
