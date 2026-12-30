"""Prepare SDF gate benches and compute matched-activity power for ws4_array."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from gate import models, trial
from int8 import power as int8_power, pulses as int8_pulses
from power import activity, recount
from screen import check_annotation, digest, dump, run
from surfing.single_rail import generic_schedule, map as mapper

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
LENGTH = 16
MATRICES = 628
CYCLES = (MATRICES - 2) * LENGTH
WEIGHT_ROWS = 4
SEED = 0x5EED_4444
VDD = 1.8
FILES = ("cells.v", "routed.v", "power_tb.sv", "vectors.hex", "power.sdf")


def vectors():
    """Generate 4 stationary weight rows + 628 back-to-back L=16 activation matrices."""
    state = SEED

    def nxt():
        nonlocal state
        state ^= (state << 13) & 0xFFFFFFFF
        state ^= state >> 17
        state ^= (state << 5) & 0xFFFFFFFF
        return state & 0xFFFF

    # Load 4 weight rows (row 0 loaded last into w_row[3]..w_row[0]).
    w_in_seq = [0xF5A3, 0x3CF9, 0x96E5, 0xC35F]
    # After 4 shifts, w_row[0]=w_in_seq[3], w_row[1]=w_in_seq[2], w_row[2]=w_in_seq[1], w_row[3]=w_in_seq[0].
    w_row = list(reversed(w_in_seq))
    lines = [f"{w:020x}" for w in w_in_seq]

    for m in range(MATRICES):
        sums = [0, 0, 0, 0]
        for i in range(LENGTH):
            val = nxt()
            act = 0xFFFF if i == m % LENGTH else val
            for c in range(4):
                dot = sum(((act >> (4 * r)) & 0xF) * ((w_row[r] >> (4 * c)) & 0xF) for r in range(4))
                sums[c] = (sums[c] + dot) & 0xFFFF
            packed = act
            for c in range(4):
                packed |= sums[c] << (16 + 16 * c)
            lines.append(f"{packed:020x}")
    return lines


def expected_results(lines, latency):
    out = []
    for m in range(MATRICES):
        row = int(lines[WEIGHT_ROWS + m * LENGTH + LENGTH - 1], 16)
        base = m * LENGTH + LENGTH - 1 + latency
        for c in range(4):
            val = (row >> (16 + 16 * c)) & 0xFFFF
            out.append(f"{base + c} {c} {val:04x}")
    return out


def pulse_roots(plan):
    return int8_power.pulse_roots(plan)


def probe_names(cells, roots):
    names = activity.pins(cells, {"launches": []})
    names.extend(("rst", "w_load", "in_valid", "in_first", "in_last"))
    for port in ("a", "w_in", *roots):
        names.extend(f"{port}[{i}]" for i in range(4 if port in roots else 16))
    return names


def window_edge(latency):
    # Start activity window after first matrix completes draining, leaving 626 full matrices.
    return LENGTH - 1 + latency


def bench(name, period, cells, roots, latency):
    pulses = []
    for port, (start, width) in roots.items():
        pulses.append(f"""    logic [3:0] {port} = 0;
    initial begin
        #(period_ps + {start});
        forever begin
            {port} = '1;
            #{width};
            {port} = '0;
            #(period_ps - {width});
        end
    end""")
    names = probe_names(cells, roots)
    probes = "\n".join(f"    assign probes[{i}] = dut.{pin.replace('/', '.')};"
                       for i, pin in enumerate(names))
    report = "\n".join(f'        emit_pin({i}, "{pin}");' for i, pin in enumerate(names))
    block = Path(activity.__file__).with_name("activity.sv.in").read_text()
    block = re.sub(r"        // Start after.*?repeat \(3\) @\(posedge capture_clk\[0\]\);\n",
                   "", block, flags=re.S)
    block = block.replace("Words - 4", "Words - 2 * Length")
    block = block.replace("int toggles", "int rises [0:PinCount-1];\n    int toggles")
    block = block.replace("toggles[k]++;", "toggles[k]++;\n                if (probes[k]) rises[k]++;")
    block = block.replace("toggles[k] = 0;", "toggles[k] = 0;\n            rises[k] = 0;")
    block = block.replace('"%s %0d %0d", name, toggles[k], high_fs[k]',
                          '"%s %0d %0d %0d", name, toggles[k], high_fs[k], rises[k]')
    block = block.replace("@COUNT@", str(len(names))).replace("@TAPS@", probes)
    block = block.replace("@REPORT@", report)
    values = dict(PERIOD=period, LENGTH=LENGTH, MATRICES=MATRICES, TRIAL=name,
                  LATENCY=latency, WINDOW_EDGE=window_edge(latency),
                  PULSES="\n".join(pulses), PORTS="".join(f", .{p}" for p in roots),
                  ACTIVITY=block)
    return re.sub(r"@(\w+)@", lambda m: str(values[m[1]]),
                  (HERE / "power_tb.sv.in").read_text())


def sta(out, route, lib, period, mode, is_surf):
    relay = ""
    if is_surf:
        relay = str(out / "proxy.lib")
        proxy = int8_pulses._proxy()
        if mode == "power":
            proxy = proxy.replace("library(pulse) {", f"""library(pulse) {{
    operating_conditions(tt) {{ voltage : {VDD}; temperature : 25; process : 1; }}
    default_operating_conditions : "tt";""")
        Path(relay).write_text(proxy)
    run(["sta", "-no_init", "-exit", str(HERE / "power.tcl")], out, "sta.log",
        LIB=str(lib), RELAY_LIB=relay, NETLIST=str(route / "routed.v"),
        PARASITICS=str(route / "routed.spef"), PERIOD_PS=str(period), MODE=mode)
    log = (out / "sta.log").read_text()
    if "Warning:" in log:
        raise ValueError(f"inspect {out / 'sta.log'}")
    check_annotation(out / "parasitics.rpt")
    return log.splitlines()[0]


def prepare(name, route, lib, period, plan=None):
    timing = json.loads((route / "timing.json").read_text())
    is_surf = timing["variant"] == "surf"
    latency = timing["latency"]
    if period < timing["static"]["min_period_ps"]:
        raise ValueError(f"{route}: period {period} < static min {timing['static']['min_period_ps']}")
    if is_surf and (plan is None or plan["period_ps"] != period or not plan["passed"]):
        raise ValueError(f"{route}: surf requires a passing pulse plan at {period} ps")

    out = ROOT / "build/gate" / name
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    roots = pulse_roots(plan) if is_surf else {}
    cells = int8_power.inventory(route / "routed.v")
    kinds = {kind for kind, _ in cells.values()}
    tagged, model = models.generate(lib, kinds - {mapper.RELAY})
    if is_surf:
        model += int8_power.RELAY
    with TemporaryDirectory(dir=out) as temp:
        tagged_lib = Path(temp) / lib.name
        tagged_lib.write_text(tagged)
        version = sta(out, route, tagged_lib, period, "sdf", is_surf)
    captures = [inst for inst, (_, pins) in cells.items()
                if pins.get("Q", "").startswith(("out_sum[", "out_valid", "out_col[", "a_east["))]
    sdf, coverage = trial.delays((out / "raw.sdf").read_text(), cells, captures, model)
    if is_surf:
        sdf = int8_power.relay_delays(sdf, plan)
    (out / "power.sdf").write_text(sdf)
    (out / "cells.v").write_text(model)
    shutil.copyfile(route / "routed.v", out / "routed.v")
    (out / "vectors.hex").write_text("\n".join(vectors()) + "\n")
    (out / "power_tb.sv").write_text(bench(name, period, cells, roots, latency))
    info = dict(variant=timing["variant"], period_ps=period, latency=latency,
                dot_cycles=timing["dot_cycles"], opensta=version, annotation=coverage,
                sha256={k: digest(out / k) for k in FILES})
    dump(out / "manifest.json", info)
    print(f"Prepared {out} -> ../wave-lab/scripts/cae.sh wave-int8-gate {name}")
    return out


def read_activity(logs, cells, roots, period, latency):
    header, *lines = (logs / "power.log").read_text().splitlines()
    duration = CYCLES * period * 1000
    first = window_edge(latency) + 1
    start = (8 + WEIGHT_ROWS + first) * period * 1000 + 950 * period + 1
    if header.split() != ["window_fs", str(start), str(start + duration)]:
        raise ValueError(f"incorrect activity window: {header} vs expected {start} {start + duration}")
    measured, rises = {}, {}
    for line in lines:
        name, count, high, rising = line.split()
        count, high, rising = int(count), int(high), int(rising)
        if name in measured or count < 0 or not 0 <= high <= duration or abs(2 * rising - count) > 1:
            raise ValueError(f"invalid activity at {name}")
        if name.endswith(("/CLK", "/E", "/FAST")) and count != 2 * CYCLES:
            raise ValueError(f"missing pulse edges at {name}: {count} != {2 * CYCLES}")
        measured[name] = count, high / duration
        rises[name] = rising
    if measured.keys() != set(probe_names(cells, roots)) or measured["clk"] != (2 * CYCLES, 0.5):
        raise ValueError("incomplete activity or incorrect clock duty")
    for port, (_, width) in roots.items():
        if any(measured[f"{port}[{i}]"] != (2 * CYCLES, width / period) for i in range(4)):
            raise ValueError(f"incorrect {port} root pulses")
    if measured["rst"] != (0, 0) or measured["w_load"] != (0, 0) or measured["in_valid"] != (0, 1):
        raise ValueError("interrupted stream or weight load during measurement window")
    return measured, rises


def relay_energy(out, plan, measured, rises):
    return int8_power.relay_energy(out, plan, measured, rises)


def analyze(logs, out, route, lib, period, plan=None):
    timing = json.loads((route / "timing.json").read_text())
    is_surf = timing["variant"] == "surf"
    latency = timing["latency"]
    summary = (logs / "summary.log").read_text().splitlines()
    if (f"PASS power_tb period_ps={period} checked={MATRICES}" not in summary or
            "Regression exit code 0" not in summary or
            summary[-1] != "Log transfer exit code 0, validation exit code 0"):
        raise ValueError(f"{logs}: incomplete CAE regression")
    lines = vectors()
    if (logs / "results.log").read_text().lower().splitlines() != expected_results(lines, latency):
        raise ValueError(f"{logs}: incorrect matrix results")
    cells = int8_power.inventory(logs / "routed.v")
    roots = pulse_roots(plan) if is_surf else {}
    measured, rises = read_activity(logs, cells, roots, period, latency)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    with (out / "activity.tcl").open("w") as fp:
        for name, (count, duty) in measured.items():
            if name == "clk":
                continue
            flag = "-pins" if "/" in name else "-input_ports"
            print(f"set_power_activity {flag} {{{name}}} -activity {count / CYCLES} -duty {duty}", file=fp)
    version = sta(out, route, lib, period, "power", is_surf)
    annotated, missing = (out / "coverage.rpt").read_text().split("Unannotated pins:")
    outputs = ({"out_valid", "out_col[0]", "out_col[1]"}
               | {f"out_sum[{i}]" for i in range(16)}
               | {f"a_east[{i}]" for i in range(16)})
    if (set(re.findall(r"^\s*user (\S+)", annotated, re.M)) != measured.keys() - {"clk"}
            or set(missing.split()) != outputs | {"clk"}):
        raise ValueError(f"incomplete pin annotation in {out}: missing={missing}")
    power = recount.power_summary(out, measured, CYCLES, period, VDD)
    power.pop("delay_cells", None)
    power.pop("delay_cells_w", None)
    terms = relay_energy(out, plan, measured, rises) if is_surf else {}
    total_pj = power.pop("pj_per_result") + terms.get("relay_intrinsic_pj", 0.0) + terms.get("relay_bias_pj", 0.0)
    gmac_s = 16.0 / (period / 1000.0)  # 16 MACs per cycle!
    cell_um2 = timing["area"]["cell_um2"]
    gmac_s_mm2 = gmac_s / (cell_um2 / 1e6)
    mw = total_pj / (period / 1000.0)
    result = dict(
        variant=timing["variant"], period_ps=period, latency=latency, dot_cycles=timing["dot_cycles"],
        cell_um2=cell_um2, gmac_s=gmac_s, gmac_s_mm2=gmac_s_mm2, mw=mw,
        pj_per_cycle_16mac=total_pj, pj_per_mac=total_pj / 16.0,
        liberty=power, **terms, opensta=version, logs=str(logs),
    )
    dump(out / "energy.json", result)
    print(f"{timing['variant']} @ {period} ps: {gmac_s:.2f} GMAC/s, {gmac_s_mm2:.1f} GMAC/s/mm^2, "
          f"{mw:.2f} mW, {total_pj/16:.3f} pJ/MAC (cell={cell_um2:.1f} um^2)")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("name")
    p.add_argument("route", type=Path)
    p.add_argument("--period-ps", type=int, required=True)
    p.add_argument("--plan", type=Path)
    a = sub.add_parser("analyze")
    a.add_argument("logs", type=Path)
    a.add_argument("out", type=Path)
    a.add_argument("route", type=Path)
    a.add_argument("--period-ps", type=int, required=True)
    a.add_argument("--plan", type=Path)
    args = parser.parse_args()
    lib = Path(os.environ["SKY130HD"]).resolve() / mapper.TT
    plan = json.loads(args.plan.read_text()) if args.plan else None
    if args.cmd == "prepare":
        prepare(args.name, args.route.resolve(), lib, args.period_ps, plan)
    else:
        analyze(args.logs.resolve(), args.out.resolve(), args.route.resolve(), lib, args.period_ps, plan)


if __name__ == "__main__":
    main()
