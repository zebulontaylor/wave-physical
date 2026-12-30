"""Synthesize, place, route, and time 4x4 or 8x8 macro-based WS systolic arrays."""

import argparse
from collections import Counter, defaultdict
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess

from scripts.pulse import check_pulses
from ws4.build import LIB, ROOT, RTL, run

HERE = Path(__file__).resolve().parent


def macro_grid_spec(size):
    """Return site-aligned floorplan and macro grid coordinates for 4x4 or 8x8 array."""
    # ws4_dot_macro die is 78.20 x 95.20 um (170*0.46 x 35*2.72).
    mw, mh = 78.20, 95.20
    x_gap = 14.72  # 32 * 0.46 um vertical channel between macros
    pitch_x = mw + x_gap  # 92.92 um
    if size == 4:
        # 1 row x 4 cols of macros; shell below (114.24 um) + bus channel above (38.08 um).
        die_w = 408.24  # core 388.24 (844 * 0.46)
        die_h = 267.52  # core 247.52 (91 * 2.72)
        y_row0 = 124.24  # 10 + 42 * 2.72
        coords = [(f"m_r0_c{c}", round(21.04 + c * pitch_x, 2), y_row0) for c in range(4)]
        return dict(top="ws4_macro_array", die_w=die_w, die_h=die_h, macros=coords, macs=16, lat_base=10)
    if size == 8:
        # 2 rows x 8 cols of macros (16 macros = 64 MACs/cycle).
        die_w = 783.60  # core 763.60 (1660 * 0.46)
        die_h = 455.20  # core 435.20 (160 * 2.72)
        y_bot = 184.08  # 10 + 64 * 2.72 (bottom shell: 8 pair_add + 8 CSA + drain)
        y_top = 314.64  # y_bot + 95.20 + 35.36 (13 * 2.72 inter-row channel)
        coords = []
        for c in range(8):
            x = round(21.04 + c * pitch_x, 2)
            coords.append((f"m_r0_c{c}", x, y_top))
            coords.append((f"m_r1_c{c}", x, y_bot))
        return dict(top="ws8_macro_array", die_w=die_w, die_h=die_h, macros=coords, macs=64, lat_base=15)
    raise ValueError(f"unsupported array size {size}; expected 4 or 8")


def synth_array(folder, macro_dir, size, dot_cycles, lib):
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    spec = macro_grid_spec(size)
    top_name = spec["top"]
    macro_lib = macro_dir / "ws4_dot_macro.lib"

    script = f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib -ignore_miss_func "{macro_lib}"
read_verilog -sv -D WS4_MACRO_MAPPED -D WS4_TOP_MAPPED -D WS4_SURF "{RTL / 'ws4_macro.sv'}"
chparam -set DOT_CYCLES {dot_cycles} {top_name}
synth -top {top_name} -flatten -noabc
dfflegalize -cell $_DFF_P_ 01
dfflibmap -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -dont_use sky130_fd_sc_hd__mux* -liberty "{lib}"
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
"""
    (folder / "map.ys").write_text(script)
    run(folder, ["yosys", "map.ys"], "map.log")

    top = json.loads((folder / "full.json").read_text())["modules"][top_name]
    rename = []
    macro_count = 0
    for i, (name, cell) in enumerate(top["cells"].items()):
        if cell["type"] == "ws4_dot_macro":
            macro_count += 1
            if size == 4:
                m = re.fullmatch(r"gen_col\[([0-3])\]\.u_dot", name)
                if not m:
                    raise ValueError(f"unexpected macro instance {name}")
                new = f"m_r0_c{m.group(1)}"
            else:
                m = re.fullmatch(r"gen_col\[([0-7])\]\.u_dot_(top|bot)", name)
                if not m:
                    raise ValueError(f"unexpected macro instance {name}")
                row = 0 if m.group(2) == "top" else 1
                new = f"m_r{row}_c{m.group(1)}"
        else:
            new = f"u{i}"
        rename.append(f"rename {name} {new}")
    if macro_count != len(spec["macros"]):
        raise ValueError(f"expected {len(spec['macros'])} ws4_dot_macro instances, found {macro_count}")

    (folder / "names.ys").write_text(
        f"read_json full.json\ncd {top_name}\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")
    cells = json.loads((folder / "mapped.json").read_text())["modules"][top_name]["cells"]
    counts = Counter(c["type"] for c in cells.values())
    ffs = sum(v for k, v in counts.items() if "dfxtp_" in k)
    meta = dict(size=size, top=top_name, dot_cycles=dot_cycles, latency=dot_cycles + spec["lat_base"],
                macs_per_cycle=spec["macs"], macro_count=macro_count, macro_dir=str(macro_dir))
    (folder / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    place_lines = [
        f"place_macro -macro_name {name} -location {{{x} {y}}} -orientation R0 -exact"
        for name, x, y in spec["macros"]
    ]
    (folder / "macros_place.tcl").write_text("\n".join(place_lines) + "\n")
    print(f"Mapped {top_name} (DOT_CYCLES={dot_cycles}): {macro_count} ws4_dot_macro + "
          f"{sum(counts.values()) - macro_count} shell cells ({ffs} shell FFs)", flush=True)


def route_array(folder, macro_dir, size, target_ns):
    spec = macro_grid_spec(size)
    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / "array_route.tcl", folder / "array_route.tcl")
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", "array_route.tcl"],
            "openroad.log",
            TOP_NAME=spec["top"],
            MACRO_LEF=str(macro_dir / "ws4_dot_macro.lef"),
            MACRO_LIB=str(macro_dir / "ws4_dot_macro.lib"),
            TARGET_NS=str(target_ns),
            DIE_W=str(spec["die_w"]),
            DIE_H=str(spec["die_h"]))


def time_array(folder, macro_dir, lib):
    meta = json.loads((folder / "meta.json").read_text())
    macro_pulses = json.loads((macro_dir / "pulses.json").read_text())
    macro_cell_um2 = macro_pulses["area"]["cell_um2"]
    macro_die_um2 = macro_pulses["area"]["die_um2"]
    run(folder, ["sta", "-no_init", "-exit", str(HERE / "array_timing.tcl")], "timing.log",
        LIB=str(lib), MACRO_LIB=str(macro_dir / "ws4_dot_macro.lib"), TOP_NAME=meta["top"])
    if "Warning:" in (folder / "timing.log").read_text():
        raise ValueError(f"inspect {folder / 'timing.log'}")
    lines = (folder / "annotation.rpt").read_text().splitlines()
    last_row = 0 if meta["size"] == 4 else 1
    allowed = rf"clkload\d+/[XY]|m_r\d+_c\d+/(VDD|VSS)|m_r{last_row}_c\d+/w_out\[\d+\]"
    if (len(lines) < 2 or lines[0] != f"Found {len(lines)-2} unannotated drivers."
            or lines[-1] != "Found 0 partially unannotated drivers."
            or any(not re.fullmatch(allowed, d.strip()) for d in lines[1:-1])):
        raise ValueError(f"incomplete SPEF annotation: {lines[:8]}")
    for name in ("limits.rpt", "min_period.rpt"):
        if (folder / name).read_text().strip():
            raise ValueError(f"inspect {folder / name}")

    by_group = defaultdict(float)
    shell_flops = set()
    macro_insts = set()
    for row in (folder / "cells.tsv").read_text().splitlines():
        name, kind, um2 = row.split()
        kind = kind.removeprefix("sky130_fd_sc_hd__")
        if kind == "tapvpwrvgnd_1":
            continue
        if kind == "ws4_dot_macro":
            macro_insts.add(name)
            by_group["macro_die"] += float(um2)
            continue
        if name.startswith("clk"):
            g = "clock_tree"
        elif kind.startswith("dfxtp_"):
            g = "shell_registers"
            shell_flops.add(name)
        else:
            g = "shell_logic"
        by_group[g] += float(um2)

    shell_cell_um2 = by_group["clock_tree"] + by_group["shell_registers"] + by_group["shell_logic"]
    total_cell_um2 = shell_cell_um2 + len(macro_insts) * macro_cell_um2
    log = (folder / "openroad.log").read_text()
    if ("ROUTE routed=1 drc=0 antenna=0" not in log or "[ERROR" in log or
            not all(f"All shapes on net {r} are connected" in log for r in ("VDD", "VSS"))):
        raise ValueError("unclean array route")
    core, = re.findall(r"^Core area ([0-9.]+)$", log, re.M)
    die, = re.findall(r"^Die area ([0-9.]+)$", log, re.M)

    paths = defaultdict(list)
    for line in (folder / "paths.tsv").read_text().splitlines():
        group, sense, edge, start, end, slack = line.split()
        paths[group, sense].append((float(slack), start, end, edge))
    details = {}
    for group in ("ff", "input"):
        for sense in ("max", "min"):
            slack, start, end, edge = min(paths[group, sense])
            row = dict(start=start, end=end, edge=edge, slack_at_10ns_ps=round(slack, 4))
            if (group, sense) == ("ff", "min"):
                if slack < 0:
                    raise ValueError(f"register hold violation: {row}")
            else:
                factor = 2 if group == "input" else 1
                row["min_period_ps"] = math.ceil(10000 - factor * slack)
            details[f"{group}_{sense}"] = row

    clk_pins = {f"{f}/CLK" for f in shell_flops}
    width = check_pulses(folder / "clock_width.rpt", clk_pins, 20)
    clk_pw_min = max(width["min_period_ps"], macro_pulses["clock_width"]["min_period_ps"])
    static_min = max(clk_pw_min, *(r.get("min_period_ps", 0) for r in details.values()))

    # Analyze inter-macro clk & pulse arrivals/skew.
    mpins = defaultdict(dict)
    for line in (folder / "macro_pins.tsv").read_text().splitlines():
        cname, pname, cap, r0, r1, f0, f1, rs, fs = line.split("\t")
        mpins[cname][pname] = dict(cap_ff=round(float(cap), 3), r0=round(float(r0), 2),
                                   r1=round(float(r1), 2), f0=round(float(f0), 2),
                                   f1=round(float(f1), 2), rs=round(float(rs), 2), fs=round(float(fs), 2))
    clk_arrs = [v["clk"]["r1"] for v in mpins.values()]
    clk_early = [v["clk"]["r0"] for v in mpins.values()]
    macro_clk_skew = round(max(clk_arrs) - min(clk_early), 2)
    pulse_skew = {}
    for pname in ("fast0", "eval0", "fast1", "eval1"):
        rels = [v[pname]["r1"] - v["clk"]["r1"] for v in mpins.values()]
        pulse_skew[pname] = dict(
            min_wire_ps=round(min(v[pname]["r0"] for v in mpins.values()), 2),
            max_wire_ps=round(max(v[pname]["r1"] for v in mpins.values()), 2),
            rel_to_clk_span_ps=round(max(rels) - min(rels), 2),
        )
    caps = [float(line.split()[1]) for line in (folder / "clock_caps.tsv").read_text().splitlines()]

    summary = dict(
        **meta,
        area=dict(
            total_cell_um2=round(total_cell_um2, 3),
            shell_cell_um2=round(shell_cell_um2, 3),
            macro_cell_um2=round(len(macro_insts) * macro_cell_um2, 3),
            macro_die_um2=round(len(macro_insts) * macro_die_um2, 3),
            core_um2=float(core),
            die_um2=float(die),
            groups_um2={k: round(v, 3) for k, v in sorted(by_group.items())},
        ),
        static=dict(
            min_period_ps=static_min,
            ff_max_ps=details["ff_max"]["min_period_ps"],
            in_max_ps=details["input_max"]["min_period_ps"],
            in_min_ps=details["input_min"]["min_period_ps"],
            clk_pw_ps=width["min_period_ps"],
            clock_load_ff=round(sum(caps), 2),
            paths=details,
        ),
        macro_skew=dict(
            macro_clk_early_ps=round(min(clk_early), 2),
            macro_clk_late_ps=round(max(clk_arrs), 2),
            macro_clk_skew_ps=macro_clk_skew,
            pulse_pins=pulse_skew,
        ),
    )
    (folder / "timing.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"{meta['top']} ({len(macro_insts)} macros, {meta['macs_per_cycle']} MACs/cyc): "
          f"total_cell={total_cell_um2:.1f} um^2 (shell={shell_cell_um2:.1f}, macros={len(macro_insts)*macro_cell_um2:.1f}), "
          f"core={float(core):.1f} um^2", flush=True)
    print(f"  static_min={static_min} ps (ff_max={details['ff_max']['min_period_ps']}, "
          f"in_max={details['input_max']['min_period_ps']}, in_min={details['input_min']['min_period_ps']}, "
          f"clk_pw={width['min_period_ps']})", flush=True)
    print(f"  macro clk: [{min(clk_early):.1f}, {max(clk_arrs):.1f}] ps (skew={macro_clk_skew:.1f} ps), "
          f"pulse skew={pulse_skew}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--macro", type=Path, required=True)
    parser.add_argument("--size", type=int, choices=[4, 8], default=4)
    parser.add_argument("--dot-cycles", type=int, choices=[2, 3], default=3)
    parser.add_argument("--target-ns", type=float, default=1.25)
    parser.add_argument("--step", choices=["map", "route", "time", "all"], default="all")
    args = parser.parse_args()
    folder = args.out.resolve()
    macro_dir = args.macro.resolve()
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    if args.step in ("map", "all"):
        synth_array(folder, macro_dir, args.size, args.dot_cycles, lib)
    if args.step in ("route", "all"):
        route_array(folder, macro_dir, args.size, args.target_ns)
    if args.step in ("time", "all"):
        time_array(folder, macro_dir, lib)


if __name__ == "__main__":
    main()
