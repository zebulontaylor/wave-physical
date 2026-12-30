"""Bound the launch interval of one routed INT8 multiplier pipeline.

All PEs share one schedule. The free capture time retains the measured clock
tree delays and assumes an ideal adjustable receiver clock. This gives an
upper bound on throughput. It excludes clock generation, ordinary register
paths and timing from the product registers into the accumulator.
"""

import argparse
from dataclasses import replace
import json
from pathlib import Path

from int8 import pulses


def _free_capture(bounds):
    """Replace the n+2 clock edge by one common absolute time C.

    For period T, setup and hold use C. The previous reset must clear by
    C+T and the next evaluation must leave the previous sample at C-T intact.
    """
    for b in bounds:
        if not b.check.startswith("capture_"):
            yield b
        elif b.target == "clk":
            yield replace(b, target="capture", cycles=b.cycles + 2)
        elif b.source == "clk":
            yield replace(b, source="capture", cycles=b.cycles - 2)
        else:
            raise ValueError(f"missing capture clock in {b}")
    yield pulses.Bound("capture", "after_launch", "clk", "capture", 0)


def _interval(bounds, target):
    """Intersect all cycle inequalities delay + coefficient * T <= 0.

    Summing around a cycle eliminates every pulse and capture offset. With
    integer edge weights, absence of a positive cycle also guarantees an
    integer solution. A positive coefficient limits how slow the clock can run.
    """
    lower, upper = 1, None
    critical, limiting, impossible = [], [], []
    worst, witness = 0, None
    for delay, coefficient, _, checks in sorted(pulses._cycles(bounds)):
        if coefficient < 0:
            minimum = -(delay // coefficient)
            if minimum > lower:
                lower, critical = minimum, checks
        elif coefficient > 0:
            maximum = -delay // coefficient
            if upper is None or maximum < upper:
                upper, limiting = maximum, checks
        elif delay > 0:
            impossible = checks
        deficit = delay + coefficient * target
        if deficit > worst:
            worst = deficit
            witness = dict(checks=checks, delay_ps=delay, period_coefficient=coefficient)
    feasible = not impossible and (upper is None or lower <= upper)
    return dict(feasible=feasible, min_period_ps=lower if feasible else None,
                max_period_ps=upper if feasible else None, critical_checks=critical,
                max_period_checks=limiting, impossible_checks=impossible,
                target_possible=not worst, worst_deficit_ps=worst, witness=witness)


def analyze(plan, target=1600):
    """Refit both pulse pairs in integer ps at the saved E width.

    Keep the scheduler's mandatory data and clock guards. Optional extra
    margin and the stricter launch-Q hold check can only narrow the interval.
    Intrinsic bounds omit the product receiver and main clock width checks.
    A feasible interval with no maximum extends to arbitrarily long periods.
    """
    if type(target) is not int or target <= 0:
        raise ValueError("expected a positive integer target period in ps")
    banks, width = plan["stages"], plan["eval_width_ps"]
    if len(banks) != 2 or any(not bank["relays"] for bank in banks):
        raise ValueError("expected two populated relay banks")
    if (type(width) is not int or width < 180 or plan["guard_ps"] != pulses.GUARD
            or plan["clock_uncertainty_ps"] != pulses.UNCERTAINTY):
        raise ValueError("invalid E width, guard or uncertainty")
    bounds = list(pulses._constraints(banks, width, plan["clock_width"]["min_period_ps"]))
    intrinsic = _interval([b for b in bounds if b.check != "clock_width"
                           and not b.check.startswith("capture_")], target)
    free = list(_free_capture(bounds))
    arbitrary = _interval(free, target)
    fixed = {}
    for n in range(1, 5):
        # Together these impose C = n*T without changing any receiver check.
        edges = [pulses.Bound("capture", f"n+{n}", "clk", "capture", 0, n),
                 pulses.Bound("capture", f"n+{n}", "capture", "clk", 0, -n)]
        fixed[str(n)] = _interval(free + edges, target)
    return dict(target_ps=target, target_possible=arbitrary["target_possible"],
                eval_width_ps=width, intrinsic=intrinsic, arbitrary_capture=arbitrary,
                fixed=fixed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="routed pulses.json")
    parser.add_argument("--target-ps", type=int, default=1600)
    args = parser.parse_args()
    result = analyze(json.loads(args.plan.read_text()), args.target_ps)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
