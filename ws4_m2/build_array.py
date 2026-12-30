"""Synthesize, place, route, and time full 4x4 (ws4_m2_array4) and 8x8 (ws4_m2_array8) WS arrays."""

import argparse
from collections import Counter, defaultdict
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ws4.build import LIB, ROOT, RTL, run
from ws4_pvt.sta_pvt import LIB_DIR

HERE = Path(__file__).resolve().parent


def array_grid_spec(size):
    """Site-aligned floorplan placing shared ws4_m2_gen (18.40 um) centered in each 4-macro half-row."""
    # ws4_m2_dot = 78.20 x 95.20 um; ws4_m2_gen = 18.40 x 95.20 um.
    # Use 12.88 um (28*0.46) gaps between dots and 12.88 um around gen so PDN straps every channel cleanly!
    if size == 4:
        # [m_r0_c0][m_r0_c1][g_0][m_r0_c2][m_r0_c3]
        # x0=18.28 -> c0:18.28..96.48, c1:109.36..187.56, g0:200.44..218.84, c2:231.72..309.92, c3:322.80..401.00
        die_w = 420.20  # core 400.20 (870 * 0.46)
        die_h = 267.52  # identical height to ws4_macro_array!
        y0 = 124.24
        coords = [
            ("m_r0_c0", 18.28, y0),
            ("m_r0_c1", 109.36, y0),
            ("g_0",     200.44, y0),
            ("m_r0_c2", 231.72, y0),
            ("m_r0_c3", 322.80, y0),
        ]
        return dict(top="ws4_m2_array4", die_w=die_w, die_h=die_h, macros=coords, macs=16, n_dots=4, n_gens=1)
    if size == 8:
        # 2 rows x ([c0][c1][g_l][c2][c3]  [c4][c5][g_r][c6][c7])
        # Left half: c0=18.28, c1=109.36, g_l=200.44, c2=231.72, c3=322.80 (end 401.00)
        # Right half (+401.12 offset, 18.40 center gap): c4=419.40, c5=510.48, g_r=601.56, c6=632.84, c7=723.92 (end 802.12)
        die_w = 821.32  # core 801.32 (1742 * 0.46)
        die_h = 455.20  # identical height to ws8_macro_array!
        y_bot = 184.08
        y_top = 314.64
        xs_dot = [18.28, 109.36, 231.72, 322.80, 419.40, 510.48, 632.84, 723.92]
        xs_gen = [200.44, 601.56]
        coords = []
        for c, x in enumerate(xs_dot):
            coords.append((f"m_r0_c{c}", x, y_top))
            coords.append((f"m_r1_c{c}", x, y_bot))
        coords.extend([
            ("g_0", xs_gen[0], y_top),
            ("g_1", xs_gen[1], y_top),
            ("g_2", xs_gen[0], y_bot),
            ("g_3", xs_gen[1], y_bot),
        ])
        return dict(top="ws4_m2_array8", die_w=die_w, die_h=die_h, macros=coords, macs=64, n_dots=16, n_gens=4)
    raise ValueError(f"unsupported size {size}")


def build_array(folder, gen_dir, dot_dir, size, target_ns=1.8, fast=False, *, trim_shell=False):
    folder = Path(folder).resolve()
    gen_dir = Path(gen_dir).resolve()
    dot_dir = Path(dot_dir).resolve()
    if folder.exists():
        raise FileExistsError(f"choose a new build to preserve {folder}")
    folder.mkdir(parents=True)
    lib = Path(os.environ["SKY130HD"]).resolve() / LIB
    spec = array_grid_spec(size)
    top_name = spec["top"]
    if fast:
        if size != 4:
            raise ValueError("The fast shell is defined only for the 4x4 array")
        spec["die_h"] = 316.48
    extra_rtl = f' "{RTL / "ws4_m2_fast_shell.sv"}"' if fast else ""

    (folder / "map.ys").write_text(f"""read_liberty -lib -ignore_miss_func "{lib}"
read_liberty -lib -ignore_miss_func "{gen_dir / 'ws4_m2_gen.lib'}"
read_liberty -lib -ignore_miss_func "{dot_dir / 'ws4_m2_dot.lib'}"
read_verilog -sv {"-D WS4_M2_FAST" if fast else ""} -D WS4_TOP_MAPPED -D WS4_M2_TOP_MAPPED "{RTL / 'ws4_macro.sv'}" "{RTL / 'ws4_m2_array.sv'}"{extra_rtl}
synth -top {top_name} -flatten -noabc
dfflegalize -cell $_DFF_P_ 01
dfflibmap -liberty "{lib}"
abc -dont_use sky130_fd_sc_hd__lpflow_* -dont_use sky130_fd_sc_hd__mux* -liberty "{lib}"
splitnets
clean -purge
delete t:$scopeinfo
check -assert
write_json full.json
""")
    run(folder, ["yosys", "map.ys"], "map.log")

    top = json.loads((folder / "full.json").read_text())["modules"][top_name]
    rename = []
    n_dots, n_gens = 0, 0
    for i, (name, cell) in enumerate(top["cells"].items()):
        if cell["type"] == "ws4_m2_dot":
            n_dots += 1
            if size == 4:
                m = re.fullmatch(r"gen_col\[([0-3])\]\.u_dot", name)
                if not m:
                    raise ValueError(f"unexpected dot instance {name}")
                new = f"m_r0_c{m.group(1)}"
            else:
                m = re.fullmatch(r"gen_col\[([0-7])\]\.u_dot_(top|bot)", name)
                if not m:
                    raise ValueError(f"unexpected dot instance {name}")
                row = 0 if m.group(2) == "top" else 1
                new = f"m_r{row}_c{m.group(1)}"
        elif cell["type"] == "ws4_m2_gen":
            n_gens += 1
            if size == 4:
                new = "g_0"
            else:
                m = re.fullmatch(r"gen_g\[([0-3])\]\.u_gen", name)
                if not m:
                    raise ValueError(f"unexpected gen instance {name}")
                new = f"g_{m.group(1)}"
        else:
            new = f"u{i}"
        rename.append(f"rename {name} {new}")
    if n_dots != spec["n_dots"] or n_gens != spec["n_gens"]:
        raise ValueError(f"macro count mismatch: dots={n_dots}, gens={n_gens}")

    (folder / "names.ys").write_text(
        f"read_json full.json\ncd {top_name}\n" + "\n".join(rename)
        + "\nrename -hide w:*\nrename -enumerate\ncd ..\n"
        + "write_verilog -noattr -noexpr mapped.v\nwrite_json mapped.json\n"
    )
    run(folder, ["yosys", "names.ys"], "names.log")
    place_lines = [
        f"place_macro -macro_name {name} -location {{{x} {y}}} -orientation R0 -exact"
        for name, x, y in spec["macros"]
    ]
    (folder / "macros_place.tcl").write_text("\n".join(place_lines) + "\n")

    locks = ROOT / "build"
    (locks / "surfing").mkdir(exist_ok=True, parents=True)
    with (locks / "surfing/spice.lock").open("a") as spice, (locks / "route.lock").open("a") as rlock:
        fcntl.flock(spice, fcntl.LOCK_EX)
        fcntl.flock(rlock, fcntl.LOCK_EX)
        shutil.copyfile(HERE / "array_route.tcl", folder / "array_route.tcl")
        run(folder, [os.environ["OPENROAD"], "-no_init", "-threads", "4", "-exit", "array_route.tcl"],
            "openroad.log",
            TOP_NAME=top_name,
            GEN_LEF=str(gen_dir / "ws4_m2_gen.lef"),
            GEN_LIB=str(gen_dir / "ws4_m2_gen.lib"),
            DOT_LEF=str(dot_dir / "ws4_m2_dot.lef"),
            DOT_LIB=str(dot_dir / "ws4_m2_dot.lib"),
            TARGET_NS=str(target_ns), M2_FAST=str(int(fast)), M2_TRIM_SHELL=str(int(trim_shell)),
            DIE_W=str(spec["die_w"]),
            DIE_H=str(spec["die_h"]))

    # Summarize routed area & shell FF timing + hierarchical multi-corner macro STA!
    gen_cell_um2 = sum(float(l.split("\t")[2]) for l in (gen_dir / "cells.tsv").read_text().splitlines()
                       if not l.split("\t")[1].removeprefix("sky130_fd_sc_hd__").startswith(("tap", "fill", "decap", "diode")))
    dot_cell_um2 = sum(float(l.split("\t")[2]) for l in (dot_dir / "cells.tsv").read_text().splitlines()
                       if not l.split("\t")[1].removeprefix("sky130_fd_sc_hd__").startswith(("tap", "fill", "decap", "diode")))
    shell_logic_um2 = 0.0
    shell_cts_um2 = 0.0
    shell_ffs = 0
    for row in (folder / "cells.tsv").read_text().splitlines():
        name, master, area = row.split("\t")
        short = master.removeprefix("sky130_fd_sc_hd__")
        if short.startswith(("tap", "fill", "decap", "diode", "ws4_m2_")):
            continue
        a = float(area)
        if name.startswith("clkbuf") or short.startswith(("clkbuf", "clkinv")):
            shell_cts_um2 += a
        else:
            shell_logic_um2 += a
        if "dfxtp_" in short:
            shell_ffs += 1
    total_cell_um2 = n_dots * dot_cell_um2 + n_gens * gen_cell_um2 + shell_logic_um2 + shell_cts_um2

    # Measure shell FF-to-FF max path, macro-to-shell setup, and inter-macro clock skew in OpenSTA (TT).
    sta_tcl = f"""
read_liberty "{lib}"
read_liberty "{gen_dir / 'ws4_m2_gen.lib'}"
read_liberty "{dot_dir / 'ws4_m2_dot.lib'}"
read_verilog "{folder / 'routed.v'}"
link_design {top_name}
read_spef "{folder / 'routed.spef'}"
create_clock -name clk -period 10.0 [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.100 [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_load 0.006 [all_outputs]
set shell_ffs [get_cells -filter "ref_name =~ *dfxtp*"]
set p_ff [find_timing_paths -path_delay max -from $shell_ffs -to $shell_ffs -group_count 1]
set ff_max [expr {{10000.0 - 1e12 * [[lindex $p_ff 0] slack]}}]
set ck_min 1e9; set ck_max -1e9
foreach p [get_pins {{m_r*/clk g_*/clk}}] {{
    set a [expr {{1000.0 * [get_property $p arrival_max_rise]}}]
    if {{$a < $ck_min}} {{ set ck_min $a }}
    if {{$a > $ck_max}} {{ set ck_max $a }}
}}
puts [format "SHELL_FF_MAX %.1f" $ff_max]
puts [format "MACRO_CLK %.1f %.1f %.1f" $ck_min $ck_max [expr {{$ck_max - $ck_min}}]]
"""
    with TemporaryDirectory() as tmp:
        (Path(tmp) / "t.tcl").write_text(sta_tcl)
        out = subprocess.run(["sta", "-no_init", "-exit", str(Path(tmp) / "t.tcl")],
                             text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT).stdout
    ff_max_ps = float(re.search(r"SHELL_FF_MAX\s+([\d.]+)", out).group(1))
    m_ck = re.search(r"MACRO_CLK\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", out)
    ck_min_ps, ck_max_ps, ck_skew_ps = map(float, m_ck.groups())

    summary = dict(
        top=top_name,
        size=size,
        macs_per_cycle=spec["macs"],
        n_dots=n_dots,
        n_gens=n_gens,
        die_w_um=spec["die_w"],
        die_h_um=spec["die_h"],
        die_area_um2=round(spec["die_w"] * spec["die_h"], 1),
        dot_cell_um2=round(dot_cell_um2, 3),
        gen_cell_um2=round(gen_cell_um2, 3),
        shell_logic_um2=round(shell_logic_um2, 3),
        shell_cts_um2=round(shell_cts_um2, 3),
        shell_ffs=shell_ffs,
        total_cell_um2=round(total_cell_um2, 2),
        um2_per_mac=round(total_cell_um2 / spec["macs"], 2),
        shell_ff_max_tt_ps=ff_max_ps,
        macro_clk_ins_min_ps=ck_min_ps,
        macro_clk_ins_max_ps=ck_max_ps,
        macro_clk_skew_ps=ck_skew_ps,
    )
    (folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"=== {top_name} ROUTED SUMMARY ===", flush=True)
    print(json.dumps(summary, indent=2), flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v_dir", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--size", type=int, choices=(4, 8), required=True)
    parser.add_argument("--target-ns", type=float, default=1.8)
    args = parser.parse_args()
    build_array(args.out, args.v_dir / "gen", args.v_dir / "dot", args.size, target_ns=args.target_ns)


if __name__ == "__main__":
    main()
