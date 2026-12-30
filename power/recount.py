#!/usr/bin/env python3
"""Recalculate switching power and check the saved energy comparisons."""

from hashlib import sha256
import json
import math
from pathlib import Path
from struct import Struct


VOLTAGES = {"tt_025C_1v80": 1.8, "ff_n40C_1v95": 1.95, "ss_n40C_1v40": 1.4}


def leakage_roundoff(instances, watts):
    """Bound binary32 rounding in OpenSTA's per-instance leakage accumulator."""
    binary32 = Struct("f")

    def rounded(x):
        return binary32.unpack(binary32.pack(x))[0]

    # Nine significant digits recover each binary32 value. PowerResult::incr
    # visits instances in pointer order. Nonnegative partial sums cannot
    # exceed the reported sum, so every addition costs at most half its ULP.
    values = [rounded(row[2]) for row in instances.values()]
    total = rounded(watts)
    if min(values) < 0 or not math.isfinite(total) or total <= 0:
        return False
    half_ulp = 2.0 ** max(-150, math.frexp(total)[1] - 25)
    return abs(math.fsum(values) - total) <= (len(values) - 1) * half_ulp


def power_summary(out, measured, cycles, period, voltage):
    lines = (out / "power.rpt").read_text().splitlines()
    if "(Watts)" not in lines[1]:
        raise ValueError("expected power in watts")
    groups = {r[0]: list(map(float, r[1:5])) for r in (line.split() for line in lines)
              if r[0] in ("Total", "Clock", "Sequential", "Combinational")}
    internal, switching, leakage, total = groups["Total"]
    instances = {r[4]: list(map(float, r[:4])) for r in
                 (line.split() for line in (out / "instances.rpt").read_text().splitlines()[3:])}
    cell_names = {pin.split("/")[0] for pin in measured if "/" in pin}
    if (instances.keys() != cell_names or total <= 0 or
            not math.isclose(internal + switching + leakage, total, rel_tol=1e-5) or
            not math.isclose(sum(r[3] for r in instances.values()), total, rel_tol=1e-5)):
        raise ValueError("incomplete per-instance power")
    caps = {k: float(v) for k, v in (line.split() for line in (out / "caps.tsv").read_text().splitlines())}
    drivers = {name for name in measured if not name.startswith("clkload")
               and name.endswith(("/Q", "/X", "/Y"))}
    if caps.keys() != drivers:
        raise ValueError("missing output capacitances")
    # OpenSTA returns capacitances in F. Each full charge/discharge costs CV².
    recomputed = 0.0
    for pin, cap in caps.items():
        expected = 0.5 * cap * voltage**2 * measured[pin][0] / (cycles * period * 1e-12)
        actual = instances[pin.split("/")[0]][1]
        recomputed += expected
        if not math.isclose(expected, actual, rel_tol=1e-5):
            raise ValueError(f"{pin}: {actual} W switching disagrees with {expected} W from toggles")
    if not math.isclose(recomputed, switching, rel_tol=1e-5):
        raise ValueError("switching total disagrees with the net loads and toggles")
    for index, watts in enumerate((internal, switching, leakage)):
        if not math.isclose(math.fsum(r[index] for r in instances.values()), watts, rel_tol=1e-5):
            group_sum = sum(groups[k][index] for k in ("Sequential", "Clock", "Combinational"))
            if (index != 2 or not leakage_roundoff(instances, watts)
                    or not math.isclose(group_sum, watts, rel_tol=1e-5)):
                raise ValueError("power breakdown disagrees with the per-cell report")
    delay = [v[3] for k, v in instances.items() if k.startswith("wp_delay_")]
    return dict(cell_pins_annotated=sum("/" in k for k in measured),
                drivers_cross_checked=len(caps), clock_buffer_load_ff=1e15 * sum(
                    cap for pin, cap in caps.items() if pin.startswith(("clkbuf_", "wp_launch_delay_"))),
                delay_cells=len(delay), delay_cells_w=sum(delay),
                internal_w=internal, switching_w=switching, leakage_w=leakage, total_w=total,
                sequential_w=groups["Sequential"][3], clock_w=groups["Clock"][3],
                combinational_w=groups["Combinational"][3], pj_per_result=period * total)


def verify_reports(out, traffic, summary):
    cycles, period = traffic["results"], traffic["period_ps"]
    for name in ("activity.txt", "power.rpt", "instances.rpt", "caps.tsv"):
        key = "power.log" if name == "activity.txt" else name
        if sha256((out / name).read_bytes()).hexdigest() != summary["sha256"][key]:
            raise ValueError(f"{out / name} changed")
    header, *lines = (out / "activity.txt").read_text().splitlines()
    _, start, stop = header.split()
    elapsed = int(stop) - int(start)
    if (elapsed != cycles * period * 1000 or period < summary["pulse_min_ps"]
            or min(summary["timing_slack_ps"].values()) < 0):
        raise ValueError("invalid observation window or timing")
    measured = {k: (int(n), int(high) / elapsed) for k, n, high in (line.split() for line in lines)}
    if len(measured) != len(lines) or measured["clk"] != (2 * cycles, 0.5):
        raise ValueError("duplicate pins or incorrect source clock")
    for key, value in power_summary(out, measured, cycles, period, VOLTAGES[traffic["corner"]]).items():
        if not math.isclose(value, summary[key], rel_tol=1e-10):
            raise ValueError(f"{out} {key} differs from saved reports")
    return measured


def recount(folder):
    report = json.loads((folder / "energy.json").read_text())
    traffic = report["traffic"]
    cycles, period = traffic["results"], traffic["period_ps"]
    if (traffic["corner"] not in VOLTAGES or traffic["latency"] != 2 or
            cycles != traffic["checked"] - 4 or cycles <= 0):
        raise ValueError("unexpected corner, latency or observation length")
    for variant in ("pipe", "wave"):
        summary = report[variant]
        out = folder / variant
        verify_reports(out, traffic, summary)
    delta = 100 * (report["wave"]["pj_per_result"] / report["pipe"]["pj_per_result"] - 1)
    if not math.isclose(delta, report["wave_change_pct"]):
        raise ValueError("incorrect energy change")
    return report


if __name__ == "__main__":
    for path in sorted(Path(__file__).resolve().parent.glob("results/*/energy.json")):
        report = recount(path.parent)
        print(f"{path.parent.name} at {report['traffic']['period_ps']} ps: "
              f"{report['pipe']['pj_per_result']:.5f} -> {report['wave']['pj_per_result']:.5f} "
              f"pJ/result ({report['wave_change_pct']:+.2f}%)")
