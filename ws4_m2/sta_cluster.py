"""Hierarchical multi-corner OpenSTA verification of the routed 4-macro shared cluster (ws4_m2_cluster).

Loads the full hierarchical routed netlist (ws4_m2_cluster + ws4_m2_gen + 4x ws4_m2_dot)
and all 6 extracted coupled SPEFs (top-level + gen + 4x dot) across all 16 SKY130 HD Liberty
corners x {0.8x, 1.0x, 1.2x} RC under +-5% OCV.

Verifies every constraint across all 4 dot macros simultaneously:
  - Inter-macro clk, wave0, wave1, wtog, rtog skew
  - Bank 0 setup (T-independent) & hold (lower bound on T)
  - Bank 1 setup (T-independent) & hold (lower bound on T)
  - Local 3-stage chopper pulse widths W_E0, W_E1 vs dlxtp_1 Liberty min_pw
  - wtog glitch-free switching margin (wtog must update strictly after E1_dot falls)
  - M=2, DOT_CYCLES=3 capture band [T_lo(PVT), T_hi(PVT)] including downstream CSA budget
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from surfing.single_rail.corners import scale_spef
from ws4_pvt.sta_pvt import LIB_DIR, measure_latch_limits

STA_TCL = r"""
read_liberty $::env(LIB)
read_verilog $::env(GEN_V)
read_verilog $::env(DOT_V)
read_verilog $::env(TOP_V)
link_design ws4_m2_cluster

read_spef $::env(TOP_SPEF)
read_spef -path u_gen $::env(GEN_SPEF)
foreach c {0 1 2 3} {
    read_spef -path "u_dot_$c" $::env(DOT_SPEF)
}

create_clock -name clk -period 1000 -waveform {0 500} [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.080 [get_ports clk]
set_input_transition 0.018 [get_ports {rst w_load w_in[*] a[*]}]
set_input_delay 0.0 -clock clk [get_ports {rst w_load w_in[*] a[*]}]
set_load 0.012 [all_outputs]

# Streaming mode: rst=0, en_l=1, wtog=0 (writes slot0), rtog=0 (reads slot0).
set_case_analysis 0 [get_ports rst]
set_case_analysis 1 [get_pins u_gen/u_enl/Q]
set_case_analysis 0 [get_pins u_gen/u_ra2/X]
set_case_analysis 0 [get_pins u_gen/gen_wtog_s/Q]
set_case_analysis 0 [get_pins u_gen/u_rt/Q]

# PASS 1: Opening edges (wave0/wave1 -> chop_g/A -> GATE rise) + datapath propagation.
set chop_gs [get_cells {u_dot_*/reg_chop0_g u_dot_*/reg_chop1_g u_gen/gen_chopg_g}]
set_disable_timing -from B -to Y $chop_gs
report_checks -unconstrained -path_delay min_max > /dev/null

# 1. Inter-macro clock insertion across all 4 dot macros + shared generator.
set lck_min 1e9; set lck_max -1e9
foreach p [get_pins {u_dot_*/u_aq_*/CLK u_dot_*/u_wq_*/CLK}] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $lck_min} { set lck_min $n }
    if {$x > $lck_max} { set lck_max $x }
}
set gck_min [expr {1000.0 * [get_property [get_pins u_gen/u_clkroot/Y] arrival_min_rise]}]
set gck_max [expr {1000.0 * [get_property [get_pins u_gen/u_clkroot/Y] arrival_max_rise]}]
set wave1_fork [expr {1000.0 * [get_property [get_pins u_gen/gen_drv_w1b/Y] arrival_min_rise]}]
puts [format "CLK %.2f %.2f %.2f %.2f %.2f" $lck_min $lck_max $gck_min $gck_max $wave1_fork]

# 2. Inter-macro wave0 / wave1 arrival skew across all 4 dot macros.
set w0_min 1e9; set w0_max -1e9; set w1_min 1e9; set w1_max -1e9
set w0_im_min 1e9; set w0_im_max -1e9; set w1_im_min 1e9; set w1_im_max -1e9
foreach p [get_pins u_dot_*/reg_chop0_g/A] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $w0_min} { set w0_min $n }
    if {$x > $w0_max} { set w0_max $x }
    if {$x < $w0_im_min} { set w0_im_min $x }
    if {$x > $w0_im_max} { set w0_im_max $x }
}
foreach p [get_pins u_dot_*/reg_chop1_g/A] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $w1_min} { set w1_min $n }
    if {$x > $w1_max} { set w1_max $x }
    if {$x < $w1_im_min} { set w1_im_min $x }
    if {$x > $w1_im_max} { set w1_im_max $x }
}
puts [format "WAVE %.2f %.2f %.2f %.2f %.2f %.2f" $w0_min $w0_max $w1_min $w1_max [expr {$w0_im_max - $w0_im_min}] [expr {$w1_im_max - $w1_im_min}]]

# 3. Section 0 min/max across ALL 4x15 = 60 Bank 0 latches.
set s0_min 1e9; set s0_max -1e9
foreach p [get_pins u_dot_*/reg_l0_*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s0_min} { set s0_min $lo }
    if {$hi > $s0_max} { set s0_max $hi }
}
puts [format "S0 %.2f %.2f" $s0_min $s0_max]

# 4. Bank 0 & Bank 1 opening edges across all 4 macros.
set e0o_min 1e9; set e0o_max -1e9
foreach p [get_pins u_dot_*/reg_l0_*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e0o_min} { set e0o_min $ro }
    if {$rx > $e0o_max} { set e0o_max $rx }
}
set e1o_min 1e9; set e1o_max -1e9
foreach p [get_pins u_dot_*/reg_slot0_b*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e1o_min} { set e1o_min $ro }
    if {$rx > $e1o_max} { set e1o_max $rx }
}

# 5. Section 1 min/max across ALL 4x10 = 40 Bank 1 slot0 latches.
set s1_min 1e9; set s1_max -1e9
foreach p [get_pins u_dot_*/reg_slot0_b*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s1_min} { set s1_min $lo }
    if {$hi > $s1_max} { set s1_max $hi }
}
puts [format "S1 %.2f %.2f" $s1_min $s1_max]

# 6. Output dot_q arrival (from slot0 through 2:1 mux -> dot_q output port).
set out_max 0.0
foreach p [get_pins u_dot_*/reg_mux_i_*/Y] {
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$hi > $out_max} { set out_max $hi }
}
set wq_max 0.0
foreach p [get_pins u_dot_*/u_wq_*/D] {
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$hi > $wq_max} { set wq_max $hi }
}
puts [format "OUT %.2f %.2f" $out_max $wq_max]

# 7. Slews at Bank 0/1 latch GATE pins.
set g_slew 0.0
foreach p [get_pins {u_dot_*/reg_l0_*/GATE u_dot_*/reg_slot0_b*/GATE}] {
    set v [lindex [$p vertices] 0]
    set sr [expr {1e12 * [$v slew rise max]}]
    set sf [expr {1e12 * [$v slew fall max]}]
    if {$sr > $g_slew} { set g_slew $sr }
    if {$sf > $g_slew} { set g_slew $sf }
}
puts [format "SLEW %.1f" $g_slew]

# PASS 2: Closing edges (wave -> chop0/1/2 -> chop_g/B -> GATE fall) + wtog glitch check!
unset_disable_timing -from B -to Y $chop_gs
set_disable_timing -from A -to Y $chop_gs
report_checks -unconstrained -path_delay min_max > /dev/null

set e0c_min 1e9; set e0c_max -1e9
foreach p [get_pins u_dot_*/reg_l0_*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e0c_min} { set e0c_min $fo }
    if {$fx > $e0c_max} { set e0c_max $fx }
}
set e1c_min 1e9; set e1c_max -1e9
foreach p [get_pins u_dot_*/reg_slot0_b*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e1c_min} { set e1c_min $fo }
    if {$fx > $e1c_max} { set e1c_max $fx }
}
# Check glitch-free wtog update: earliest wtog arrival at any dot's g1_gate_1/B must be AFTER
# latest e1_buf falling at any dot's g1_gate_1/A!
set e1b_fall_max -1e9
foreach p [get_pins u_dot_*/reg_g1_gate_1/A] {
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fx > $e1b_fall_max} { set e1b_fall_max $fx }
}
# Pass 3: Measure exact earliest wtog transition at dot g1_gate_1/B (through wtog_s GATE->Q).
unset_case_analysis [get_pins u_gen/gen_wtog_s/Q]
set_disable_timing -from D -to Q [get_cells u_gen/gen_wtog_s]
report_checks -unconstrained -path_delay min_max > /dev/null
set wtog_min 1e9; set wtog_max -1e9
foreach p [get_pins u_dot_*/reg_g1_gate_1/B] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $wtog_min} { set wtog_min $lo }
    if {$hi > $wtog_max} { set wtog_max $hi }
}
puts [format "E0 %.2f %.2f %.2f %.2f" $e0o_min $e0o_max $e0c_min $e0c_max]
puts [format "E1 %.2f %.2f %.2f %.2f" $e1o_min $e1o_max $e1c_min $e1c_max]
puts [format "WTOG %.2f %.2f %.2f" $e1b_fall_max $wtog_min $wtog_max]
"""


def evaluate_corner(root_dir, lib, spefs, ocv=0.05, unc_ps=20.0):
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "run.tcl").write_text(STA_TCL)
        p = subprocess.run(
            ["sta", "-no_init", "-exit", "run.tcl"], cwd=tdir, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={
                **os.environ,
                "LIB": str(lib),
                "GEN_V": str(root_dir / "gen/routed.v"),
                "DOT_V": str(root_dir / "dot/routed.v"),
                "TOP_V": str(root_dir / "cluster4/routed.v"),
                "GEN_SPEF": str(spefs["gen"]),
                "DOT_SPEF": str(spefs["dot"]),
                "TOP_SPEF": str(spefs["top"]),
            },
        )
        if p.returncode:
            raise RuntimeError(f"STA failed on {lib.name}:\n{p.stdout[-1500:]}")
        vals = {}
        for line in p.stdout.splitlines():
            parts = line.split()
            if parts and parts[0] in ("CLK", "WAVE", "S0", "E0", "S1", "E1", "OUT", "SLEW", "WTOG"):
                vals[parts[0]] = [float(x) for x in parts[1:]]

    lck_min, lck_max, gck_min, gck_max, wave1_fork = vals["CLK"]
    w0_min, w0_max, w1_min, w1_max, w0_im_skew, w1_im_skew = vals["WAVE"]
    s0_min, s0_max = vals["S0"]
    e0o_min, e0o_max, e0c_min, e0c_max = vals["E0"]
    s1_min, s1_max = vals["S1"]
    e1o_min, e1o_max, e1c_min, e1c_max = vals["E1"]
    out_max, wq_max = vals["OUT"]
    g_slew, = vals["SLEW"]
    e1b_fall_max, wtog_min, wtog_max = vals["WTOG"]

    lt_su, lt_ho, lt_min_pw = measure_latch_limits(lib, g_slew / 1000.0)

    # Measure relative to launch clock insertion (common top-level CTS delay cancels!).
    s0_min_r = s0_min - lck_min
    s0_max_r = s0_max - lck_min
    e0o_min_r = e0o_min - lck_max
    e0c_min_r = e0c_min - lck_max
    e0c_max_r = e0c_max - lck_min
    s1_min_r = s1_min - lck_min
    s1_max_r = s1_max - lck_min
    e1o_min_r = e1o_min - lck_max
    e1c_min_r = e1c_min - lck_max
    e1c_max_r = e1c_max - lck_min
    out_max_r = out_max - lck_min
    wq_max_r = wq_max - lck_min
    # wtog glitch-free margin: wtog arriving at dot g1_gate_1/B must strictly trail e1_buf falling at g1_gate_1/A.
    # Both fork at u_gen/gen_drv_w1b/Y (wave1), so only post-wave1 divergence gets +-OCV.
    wtog_post_fork = wtog_min - wave1_fork
    e1b_post_fork = e1b_fall_max - wave1_fork
    wtog_m = wtog_post_fork * (1 - ocv) - e1b_post_fork * (1 + ocv)

    # Per-macro pulse widths (remove common spine min/max spread while keeping inter-macro skew).
    w_e0 = (e0c_min - e0o_max) + (w0_max - w0_min) - w0_im_skew
    w_e1 = (e1c_min - e1o_max) + (w1_max - w1_min) - w1_im_skew
    pw0_m = w_e0 * (1 - ocv) - lt_min_pw
    pw1_m = w_e1 * (1 - ocv) - lt_min_pw

    # T-independent setup checks across all 4 macros simultaneously!
    s0_su_m = e0c_min_r * (1 - ocv) - (s0_max_r * (1 + ocv) + lt_su + unc_ps)
    s1_su_m = e1c_min_r * (1 - ocv) - (s1_max_r * (1 + ocv) + lt_su + unc_ps)

    # M=2, DOT_CYCLES=3 frequency band [T_lo, T_hi]:
    # Include a realistic 3-gate downstream CSA budget (~0.40 * S0_max, ~1.0 ns TT) on dot_q -> CSA FF,
    # plus next-cycle wtog setup (wtog_max must settle before next cycle's E1 opens!).
    csa_budget = 0.40 * s0_max_r
    t_b0_ho = e0c_max_r * (1 + ocv) - s0_min_r * (1 - ocv) + lt_ho + unc_ps
    t_b1_ho = e1c_max_r * (1 + ocv) - s1_min_r * (1 - ocv) + lt_ho + unc_ps
    t_cap3_su = (max(out_max_r, e1c_max_r + max(0.0, out_max_r - s1_max_r)) * (1 + ocv) + csa_budget + unc_ps) / 3.0
    t_spine = 2.0 * max(w_e0, w_e1) * (1 + ocv) + 2.0 * unc_ps
    t_wtog_next = (wtog_max - wave1_fork) * (1 + ocv) - (e1o_min - wave1_fork) * (1 - ocv) + unc_ps
    t_lo = max(t_b0_ho, t_b1_ho, t_cap3_su, t_spine, t_wtog_next, wq_max_r * (1 + ocv) + unc_ps)

    # M=2, k=3 upper bound: launch n+2 opens slot[n mod 2] at 2*T + e1o_min_r >= 3*T + th!
    t_hi = e1o_min_r * (1 - ocv) - (unc_ps + 50.0)
    band_ratio = t_hi / t_lo if t_lo > 0 else 0.0

    # Equivalent registered pipe2 lower bound on same Section 0:
    pipe2_t = s0_max_r * (1 + ocv) + lt_su + unc_ps

    passed = all(m > 0 for m in (s0_su_m, s1_su_m, pw0_m, pw1_m, wtog_m)) and (t_hi > t_lo * 1.15)
    return dict(
        corner=lib.stem.removeprefix("sky130_fd_sc_hd__"),
        passed=passed,
        clk_skew_ps=round(lck_max - lck_min, 2),
        wave0_skew_ps=round(w0_im_skew, 2),
        wave1_skew_ps=round(w1_im_skew, 2),
        s0_max_ps=round(s0_max_r, 1),
        e0_close_ps=round(e0c_min_r, 1),
        s0_su_m_ps=round(s0_su_m, 1),
        s1_max_ps=round(s1_max_r, 1),
        e1_open_ps=round(e1o_min_r, 1),
        e1_close_ps=round(e1c_min_r, 1),
        s1_su_m_ps=round(s1_su_m, 1),
        w_e_ps=round(min(w_e0, w_e1), 1),
        pw_m_ps=round(min(pw0_m, pw1_m), 1),
        wtog_m_ps=round(wtog_m, 1),
        t_lo_ps=round(t_lo, 1),
        t_hi_ps=round(t_hi, 1),
        band_ratio=round(band_ratio, 3),
        pipe2_t_ps=round(pipe2_t, 1),
        t_lo_vs_pipe2=round(t_lo / pipe2_t, 3),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--ocv", type=float, default=0.05)
    parser.add_argument("--rc", type=float, nargs="+", default=[1.0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    libs = sorted(LIB_DIR.glob("sky130_fd_sc_hd__*.lib"))
    raw_spefs = {k: (root / p / "routed.spef").read_text()
                 for k, p in (("gen", "gen"), ("dot", "dot"), ("top", "cluster4"))}

    all_rows = []
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rc in args.rc:
            if rc == 1.0:
                spefs = {k: root / p / "routed.spef" for k, p in (("gen", "gen"), ("dot", "dot"), ("top", "cluster4"))}
            else:
                spefs = {}
                for k, txt in raw_spefs.items():
                    sp = tdir / f"{k}_rc{rc:g}.spef"
                    sp.write_text(scale_spef(txt, rc))
                    spefs[k] = sp
            print(f"\n=== 4-Macro Shared Cluster ({root.name}) | RC={rc:g}x | OCV=+-{args.ocv*100:.0f}% ===")
            print(f"{'Corner':17s} | {'Pass':4s} | {'wSkw':5s} | {'S0_max':6s} {'S0su':6s} | {'S1_max':6s} {'S1su':6s} | {'pw_m':5s} {'wt_m':5s} | {'[T_lo .. T_hi]':17s} {'Band':5s} {'/p2':5s}")
            print("-" * 122)
            for lib in libs:
                row = evaluate_corner(root, lib, spefs, ocv=args.ocv)
                row["rc"] = rc
                all_rows.append(row)
                print(
                    f"{row['corner']:17s} | {'PASS' if row['passed'] else 'FAIL':4s} | "
                    f"{max(row['wave0_skew_ps'], row['wave1_skew_ps']):5.1f} | "
                    f"{row['s0_max_ps']:6.0f} {row['s0_su_m_ps']:6.0f} | "
                    f"{row['s1_max_ps']:6.0f} {row['s1_su_m_ps']:6.0f} | "
                    f"{row['pw_m_ps']:5.0f} {row['wtog_m_ps']:5.0f} | "
                    f"[{row['t_lo_ps']:6.0f} .. {row['t_hi_ps']:6.0f}] {row['band_ratio']:4.2f}x {row['t_lo_vs_pipe2']:5.3f}"
                )
    n_pass = sum(r["passed"] for r in all_rows)
    print(f"\nSummary: {n_pass}/{len(all_rows)} corner-RC cases PASSED (OCV=+-{args.ocv*100:.0f}%).")
    if args.out:
        args.out.write_text(json.dumps(all_rows, indent=2) + "\n")
    if n_pass != len(all_rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
