"""Characterize the routed ws4_dot_macro hard macro (area, clock skew, OpenSTA pulse bounds)."""

import argparse
from collections import Counter, defaultdict
import json
from math import ceil, floor, isfinite
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from int8 import overlap as int8_overlap, pulses as int8_pulses
from scripts.pulse import check_pulses
from surfing.single_rail.generic_schedule import PROBE_SLEW_PS, relay_timing
from surfing.single_rail.map import TT
from surfing.single_rail.route import OPENROAD
from surfing.wires.report import digest

HERE = Path(__file__).resolve().parent
RELAY = re.compile(r"p30_l([01])_\d+")
PROBE = int8_pulses.PROBE


def _capture_macro(pin, evaluate, reset, ready, low, early_eval, early_reset):
    clock = pin.removesuffix("/D") + "/CLK"
    early, late = evaluate.arrivals[clock][:2]
    constraints = {"max": [], "min": []}
    for timing, control in ((evaluate, "eval"), (reset, "fast")):
        for edge in ("rise", "fall"):
            for sense in ("max", "min"):
                source, latency, margin = timing.checks[pin, sense, edge]
                if (source != f"{control}1" or not early - 0.05 <= latency <= late + 0.05
                        or not isfinite(margin)):
                    raise ValueError(f"unexpected capture path at {pin} from {source}")
                constraints[sense].append(ceil(margin))
    first, settled = evaluate.window(pin)
    reset_first, reset_settled = reset.window(pin)
    return dict(pin=pin, clock_early_ps=floor(early), clock_late_ps=ceil(late),
                setup_ps=max(0, *constraints["max"]), hold_ps=max(0, *constraints["min"]),
                first_ps=first - early_eval, settled_ps=settled + ready,
                reset_first_ps=reset_first - early_reset, reset_settled_ps=reset_settled + low)


def _measure(folder, liberty):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "proxy.lib").write_text(int8_pulses._proxy())
        env = dict(os.environ, LIB=str(liberty), NETLIST=str(folder / "routed.v"),
                   SPEF=str(folder / "routed.spef"))
        script = HERE / "macro_pulses.tcl"
        run = subprocess.run(["sta", "-no_init", "-exit", str(script)], cwd=work, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        log = folder / "pulses.log"
        log.write_text(run.stdout)
        if run.returncode or re.search(r"Error:|Warning:", run.stdout):
            raise RuntimeError(f"OpenSTA failed or issued warnings, see {log}")
        lines = (work / "annotation.rpt").read_text().splitlines()
        if (len(lines) < 2 or lines[0] != f"Found {len(lines)-2} unannotated drivers."
                or lines[-1] != "Found 0 partially unannotated drivers."
                or any(not re.fullmatch(r"clkload\d+/[XY]|VDD|VSS", d.strip()) for d in lines[1:-1])):
            raise ValueError(f"incomplete SPEF annotation: {lines[:8]}")
        evaluate, reset, captures = int8_pulses._parse(run.stdout)
        clocks = {name for name in evaluate.profiles if name.endswith("/CLK")}
        clock = check_pulses(work / "clock.rpt", clocks, int8_pulses.UNCERTAINTY)
    return evaluate, reset, captures, clock


def _bounds(evaluate, reset, captures):
    names = sorted(p[:-2] for p in evaluate.profiles if p.endswith("/X"))
    groups = {}
    for name in names:
        m = RELAY.fullmatch(name)
        if not m:
            raise ValueError(f"unknown pulse relay {name}")
        groups[name] = int(m.group(1))
    if (Counter(groups.values()) != {0: 15, 1: 10} or len(set(captures.values())) != 10
            or set(captures) != {n for n, st in groups.items() if st == 1}):
        raise ValueError("expected 15+10 relays and 10 distinct dq_* endpoints")

    banks, launches = [], {}
    ready = low = early_eval = early_reset = 0
    for stage in range(2):
        rows = []
        for name, st in groups.items():
            if st != stage:
                continue
            d, e, f, x = (f"{name}/{k}" for k in ("D", "E", "FAST", "X"))
            for timing, control in ((evaluate, "eval"), (reset, "fast")):
                if timing.sources[e] != {f"eval{stage}"} or timing.sources[f] != {f"fast{stage}"}:
                    raise ValueError(f"wrong pulse roots at {name}")
                if stage and timing.sources[d] != {f"{control}0"}:
                    raise ValueError(f"unexpected data source at {d}: {timing.sources[d]}")
            if not stage:
                sources = evaluate.sources[d]
                if not sources or sources != reset.sources[d]:
                    raise ValueError(f"missing or inconsistent launch registers at {d}")
                for clock in sorted(sources):
                    q = clock.removesuffix("/CLK") + "/Q"
                    if not clock.endswith("/CLK"):
                        raise ValueError(f"unexpected launch source {clock} at {d}")
                    if q in launches:
                        continue
                    c0, c1 = evaluate.arrivals[clock][:2]
                    times = evaluate.arrivals[q]
                    _, rise, fall = evaluate.profiles[q]
                    launches[q] = dict(col=0, clock_early_ps=floor(c0), clock_late_ps=ceil(c1),
                                       q_early_ps=floor(min(times)), q_late_ps=ceil(max(times)),
                                       q_rise_slew_ps=rise, q_fall_slew_ps=fall,
                                       **evaluate.edges(q))
            first, settled = evaluate.window(d)
            reset_first, reset_settled = reset.window(d)
            enable, fast = evaluate.clock(e), reset.clock(f)
            row = dict(name=name, col=0, first_ps=first - early_eval, settled_ps=settled + ready,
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
                row["capture"] = _capture_macro(
                    captures[name], evaluate, reset,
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
    if len(launches) != 32:
        raise ValueError(f"expected 32 launch registers (16 aq + 16 wq), got {len(launches)}")
    return banks, launches


def area_summary(folder):
    by_group = defaultdict(float)
    cells = {}
    for row in (folder / "cells.tsv").read_text().splitlines():
        name, kind, um2 = row.split()
        kind = kind.removeprefix("sky130_fd_sc_hd__")
        if kind == "tapvpwrvgnd_1":
            continue
        cells[name] = kind
        if name.startswith("clk"):
            g = "clock_tree"
        elif name.startswith(("aq_", "wq_", "dq_")):
            g = "boundary_ffs"
        elif kind == "pulse_relay":
            g = "relays"
        elif kind == "clkbuf_4" and name.startswith("p30_"):
            g = "pulse_trees"
        elif ("gdelay_" in name or kind.startswith(("clkdly", "dlygate"))) and name.startswith("p30_"):
            g = "delay_cells"
        elif name.startswith("p30_"):
            g = "dot_logic"
        else:
            g = "weight_mux"
        by_group[g] += float(um2)
    log = (folder / "openroad.log").read_text()
    if ("ROUTE routed=1 drc=0 antenna=0" not in log or "[ERROR" in log or
            not all(f"All shapes on net {r} are connected" in log for r in ("VDD", "VSS"))):
        raise ValueError("unclean macro route")
    core, = re.findall(r"^Core area ([0-9.]+)$", log, re.M)
    die, = re.findall(r"^Die area ([0-9.]+)$", log, re.M)
    return dict(cell_um2=round(sum(by_group.values()), 5), core_um2=float(core), die_um2=float(die),
                groups_um2={k: round(v, 5) for k, v in sorted(by_group.items())}, cells=len(cells))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macro", type=Path)
    parser.add_argument("--period-ps", type=int, default=None)
    args = parser.parse_args()
    folder = args.macro.resolve()
    liberty = Path(os.environ.get("SKY130HD", OPENROAD / "test/sky130hd")).resolve() / TT
    evaluate, reset, captures, clock = _measure(folder, liberty)
    banks, launches = _bounds(evaluate, reset, captures)
    probe = int8_pulses.choose(banks, launches, clock, 10000)
    min_ps = probe["min_period_ps"]
    period = args.period_ps or (ceil(min_ps / 100) * 100)
    plan = int8_pulses.choose(banks, launches, clock, period)
    plan["area"] = area_summary(folder)
    plan["sha256"] = {p.name: digest(p) for p in (folder / "routed.v", folder / "routed.spef", liberty, PROBE)}
    l0_loads = [r["x_load_ff"] for r in banks[0]["relays"]]
    l1_loads = [r["x_load_ff"] for r in banks[1]["relays"]]
    plan["x_load_ff"] = [min(l0_loads + l1_loads), max(l0_loads + l1_loads)]
    plan["l0_x_load_ff"] = [min(l0_loads), max(l0_loads)]
    plan["l1_x_load_ff"] = [min(l1_loads), max(l1_loads)]
    clk_arrs = [evaluate.arrivals[p][:2] for p in evaluate.profiles if p.endswith("/CLK")]
    plan["local_clk_ps"] = dict(
        early_ps=round(min(a[0] for a in clk_arrs), 2),
        late_ps=round(max(a[1] for a in clk_arrs), 2),
        skew_ps=round(max(a[1] for a in clk_arrs) - min(a[0] for a in clk_arrs), 2),
    )
    plan["overlap"] = int8_overlap.analyze(plan, target=1250)
    (folder / "pulses.json").write_text(json.dumps(plan, indent=2, sort_keys=True, allow_nan=False) + "\n")
    print(f"ws4_dot_macro: cell={plan['area']['cell_um2']:.1f} um^2, die={plan['area']['die_um2']:.1f} um^2")
    print(f"  local clk: {plan['local_clk_ps']}")
    print(f"  l0 X load: {plan['l0_x_load_ff'][0]:.2f}..{plan['l0_x_load_ff'][1]:.2f} fF, "
          f"l1 X load: {plan['l1_x_load_ff'][0]:.2f}..{plan['l1_x_load_ff'][1]:.2f} fF")
    print(f"  OpenSTA static: min_n+2={plan['min_period_ps']} ps, "
          f"intrinsic={plan['overlap']['intrinsic']['min_period_ps']} ps, "
          f"arbitrary={plan['overlap']['arbitrary_capture']['min_period_ps']} ps")
    for k, v in plan["overlap"]["fixed"].items():
        print(f"    n+{k}: feasible={v['feasible']}, min={v['min_period_ps']}, max={v['max_period_ps']}")


if __name__ == "__main__":
    main()
