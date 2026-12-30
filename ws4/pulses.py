"""Fit one 2-bank pulse schedule to the four routed P30 columns of ws4_array."""

import argparse
from collections import Counter
import json
from math import ceil, floor
import os
from pathlib import Path
import re
from statistics import median
import subprocess
from tempfile import TemporaryDirectory

from int8 import overlap as int8_overlap, pulses as int8_pulses
from scripts.pulse import check_pulses
from surfing.single_rail.generic_schedule import CAP_FF, PROBE_SLEW_PS, relay_timing
from surfing.single_rail.map import TT
from surfing.single_rail.route import OPENROAD
from surfing.wires.report import digest


RELAY = re.compile(r"col([0-3])_l([01])_\d+")
PROBE = int8_pulses.PROBE


def _measure(folder, liberty):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "proxy.lib").write_text(int8_pulses._proxy())
        env = dict(os.environ, LIB=str(liberty), NETLIST=str(folder / "routed.v"),
                   SPEF=str(folder / "routed.spef"))
        script = Path(__file__).with_suffix(".tcl").resolve()
        run = subprocess.run(["sta", "-no_init", "-exit", script], cwd=work, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log = folder / "pulses.log"
        log.write_text(run.stdout)
        if run.returncode or re.search(r"Error:|Warning:", run.stdout):
            raise RuntimeError(f"OpenSTA failed or issued warnings, see {log}")
        lines = (work / "annotation.rpt").read_text().splitlines()
        if (len(lines) < 2 or lines[0] != f"Found {len(lines)-2} unannotated drivers."
                or lines[-1] != "Found 0 partially unannotated drivers."
                or any(not re.fullmatch(r"clkload\d+/[XY]", d.strip()) for d in lines[1:-1])):
            raise ValueError(f"incomplete SPEF annotation: {lines[:8]}")
        evaluate, reset, captures = int8_pulses._parse(run.stdout)
        clocks = {name for name in evaluate.profiles if name.endswith("/CLK")}
        clock = check_pulses(work / "clock.rpt", clocks, int8_pulses.UNCERTAINTY)
    return evaluate, reset, captures, clock


def _bounds(evaluate, reset, captures):
    names = sorted(p[:-2] for p in evaluate.profiles if p.endswith("/X"))
    expected = {(col, i): n for col in range(4) for i, n in enumerate((15, 10))}
    groups = {}
    for name in names:
        m = RELAY.fullmatch(name)
        if not m:
            raise ValueError(f"unknown pulse relay {name}")
        groups[name] = tuple(map(int, m.groups()))
    if (Counter(groups.values()) != expected or len(set(captures.values())) != 40 or
            set(captures) != {name for name, (_, i) in groups.items() if i == 1}):
        raise ValueError("expected 15+10 relays and 10 distinct dot_q endpoints per column")

    banks, launches = [], {}
    ready = low = early_eval = early_reset = 0
    for stage in range(2):
        rows = []
        for name, (col, i) in groups.items():
            if i != stage:
                continue
            d, e, f, x = (f"{name}/{k}" for k in ("D", "E", "FAST", "X"))
            for timing, control in ((evaluate, "eval"), (reset, "fast")):
                if (timing.sources[e] != {f"eval{i}[{col}]"} or
                        timing.sources[f] != {f"fast{i}[{col}]"}):
                    raise ValueError(f"wrong pulse roots at {name}")
                if stage and timing.sources[d] != {f"{control}0[{col}]"}:
                    raise ValueError(f"unexpected data source at {d}: {timing.sources[d]}")
            if not stage:
                sources = evaluate.sources[d]
                if not sources or sources != reset.sources[d]:
                    raise ValueError(f"missing or inconsistent launch registers at {d}")
                for clock in sorted(sources):
                    q = clock.removesuffix("/CLK") + "/Q"
                    if not clock.endswith("/CLK") or (q in launches and launches[q]["col"] != col):
                        raise ValueError(f"unexpected launch source {clock} at {d}")
                    if q in launches:
                        continue
                    c0, c1 = evaluate.arrivals[clock][:2]
                    times = evaluate.arrivals[q]
                    _, rise, fall = evaluate.profiles[q]
                    launches[q] = dict(col=col, clock_early_ps=floor(c0), clock_late_ps=ceil(c1),
                                       q_early_ps=floor(min(times)), q_late_ps=ceil(max(times)),
                                       q_rise_slew_ps=rise, q_fall_slew_ps=fall,
                                       **evaluate.edges(q))
            first, settled = evaluate.window(d)
            reset_first, reset_settled = reset.window(d)
            enable, fast = evaluate.clock(e), reset.clock(f)
            row = dict(name=name, col=col, first_ps=first - early_eval, settled_ps=settled + ready,
                       reset_first_ps=reset_first - early_reset, reset_settled_ps=reset_settled + low,
                       eval_early_ps=enable["rise_early"], eval_late_ps=enable["rise_late"],
                       eval_fall_early_ps=enable["fall_early"], eval_fall_late_ps=enable["fall_late"],
                       eval_opening_ps=enable["opening"], eval_closing_ps=enable["closing"],
                       fast_opening_ps=fast["opening"], fast_closing_ps=fast["closing"],
                       **reset.edges(f))
            for pin, key in ((e, "eval"), (f, "fast"), (d, "d"), (x, "x")):
                load, up, down = evaluate.profiles[pin]
                row[key + "_load_ff"] = load
                row[key + "_rise_slew_ps"] = up
                row[key + "_fall_slew_ps"] = down
            rise, fall, high, clear, _, _ = relay_timing(row["x_load_ff"])
            row["ready_ps"] = ceil(high + max(0, row["eval_rise_slew_ps"] - PROBE_SLEW_PS) / 2)
            row["low_ps"] = ceil(clear + max(0, row["fast_fall_slew_ps"] - PROBE_SLEW_PS) / 2)
            row["x_late_ps"] = row["eval_late_ps"] + row["ready_ps"]
            row["reset_late_ps"] = row["fall_late_ps"] + row["low_ps"]
            row["x_rise_delay_ps"], row["x_reset_delay_ps"] = ceil(rise), ceil(fall)
            if stage:
                row["capture"] = int8_pulses._capture(
                    captures[name], col, evaluate, reset,
                    row["ready_ps"], row["low_ps"],
                    ceil(evaluate.slews[e][0]), ceil(reset.slews[f][1]))
            else:
                row["launch_q"] = sorted(clk.removesuffix("/CLK") + "/Q" for clk in sources)
            rows.append(row)
        ready, low = (max(r[k] for r in rows) for k in ("ready_ps", "low_ps"))
        early_eval = ceil(max(r["eval_rise_slew_ps"] for r in rows) * 2 / 3)
        early_reset = ceil(max(r["fast_fall_slew_ps"] for r in rows) * 2 / 3)
        banks.append(dict(relays=rows, x_late_ps=max(r["x_late_ps"] for r in rows),
                          reset_late_ps=max(r["reset_late_ps"] for r in rows)))
    if Counter(r["col"] for r in launches.values()) != {col: 32 for col in range(4)}:
        raise ValueError(f"expected 32 launch registers per column, got {Counter(r['col'] for r in launches.values())}")
    return banks, launches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", type=Path)
    parser.add_argument("--period-ps", type=int, default=None)
    args = parser.parse_args()
    route = args.route.resolve()
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")).resolve() / TT
    evaluate, reset, captures, clock = _measure(route, liberty)
    banks, launches = _bounds(evaluate, reset, captures)
    probe = int8_pulses.choose(banks, launches, clock, 10000)
    min_ps = probe["min_period_ps"]
    period = args.period_ps or (ceil(min_ps / 100) * 100)
    plan = int8_pulses.choose(banks, launches, clock, period)
    plan["sha256"] = {p.name: digest(p) for p in (route / "routed.v", route / "routed.spef", liberty, PROBE)}
    x_loads = [r["x_load_ff"] for b in banks for r in b["relays"]]
    plan["x_load_ff"] = [min(x_loads), max(x_loads)]
    plan["overlap"] = int8_overlap.analyze(plan, target=1600)
    out = route / "pulses.json"
    out.write_text(json.dumps(plan, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(f"ws4 surf (2-bank P30): min_period={plan['min_period_ps']} ps, "
          f"intrinsic={plan['overlap']['intrinsic']['min_period_ps']} ps, "
          f"critical={plan['critical_checks']}")
    if plan["passed"]:
        print(f"  fitted @ {period} ps: fast={plan['phases_ps']}, width={plan['widths_ps']}, "
              f"eval={plan['eval_ps']}, E={plan['eval_width_ps']}, extra_guard={plan['extra_guard_ps']} ps")
    else:
        print("  FAILED:", plan["failures"][:4])
        raise SystemExit(1)


if __name__ == "__main__":
    main()
