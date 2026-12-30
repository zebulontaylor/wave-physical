"""Multi-corner OpenSTA verification of routed ws4_pvt_macro across all 16 SKY130 HD corners.

Uses two physically exact static passes to separate the local pulse chopper's opening
path (wave -> A -> Y -> GATE rise) from its closing path (wave -> chop0/1/2 -> B -> Y
-> GATE fall), with exact routed SPEF parasitics, RC scaling (0.8x, 1.0x, 1.2x), and
differential OCV (+-5%).
"""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from surfing.single_rail.corners import scale_spef

LIB_DIR = Path(__file__).resolve().parents[1] / "build/pvt/lib"

STA_TCL = r"""
read_liberty $::env(LIB)
read_verilog $::env(VERILOG)
link_design ws4_pvt_macro
read_spef $::env(SPEF)

create_clock -name clk -period 1000 -waveform {0 500} [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.080 [get_ports clk]
set_input_transition 0.018 [get_ports {rst w_load w_in[*] a[*]}]
set_input_delay 0.0 -clock clk [get_ports {rst w_load w_in[*] a[*]}]
set_load 0.012 [all_outputs]

set_case_analysis 0 [get_ports rst]
set_case_analysis 1 [get_pins u_enl/Q]
set_case_analysis 0 [get_pins u_ra2/X]
set_case_analysis 1 [get_pins reg_wslot_s0/Q]
set_case_analysis 0 [get_pins reg_wslot_s1/Q]
set_case_analysis 0 [get_pins reg_wslot_s2/Q]

# PASS 1: Opening edge (wave -> chop_g/A -> GATE rise) + all datapath propagation.
set_disable_timing -from B -to Y [get_cells {reg_chop0_g reg_chop1_g}]
report_checks -unconstrained -path_delay min_max > /dev/null

set lck_min 1e9; set lck_max -1e9
foreach p [get_pins {aq_*/CLK wq_*/CLK}] {
    set r [expr {1000.0 * [get_property $p arrival_max_rise]}]
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    if {$n < $lck_min} { set lck_min $n }
    if {$r > $lck_max} { set lck_max $r }
}
set dck_min 1e9; set dck_max -1e9
foreach p [get_pins {dq_*/CLK rslot_*/CLK}] {
    set r [expr {1000.0 * [get_property $p arrival_max_rise]}]
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    if {$n < $dck_min} { set dck_min $n }
    if {$r > $dck_max} { set dck_max $r }
}
puts [format "CLK %.2f %.2f %.2f %.2f" $lck_min $lck_max $dck_min $dck_max]

set s0_min 1e9; set s0_max -1e9; set s0_min_p ""; set s0_max_p ""
foreach p [get_pins reg_l0_*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s0_min} { set s0_min $lo; set s0_min_p [get_property $p full_name] }
    if {$hi > $s0_max} { set s0_max $hi; set s0_max_p [get_property $p full_name] }
}
puts [format "S0 %.2f %.2f %s %s" $s0_min $s0_max $s0_min_p $s0_max_p]

set e0o_min 1e9; set e0o_max -1e9
foreach p [get_pins reg_l0_*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e0o_min} { set e0o_min $ro }
    if {$rx > $e0o_max} { set e0o_max $rx }
}
set e1o_min 1e9; set e1o_max -1e9
foreach p [get_pins reg_slot0_b*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e1o_min} { set e1o_min $ro }
    if {$rx > $e1o_max} { set e1o_max $rx }
}

# Section 1 arrivals at Bank 1 slot0_b*/D (both transparent D->Q and GATE->Q launches!).
set s1_min 1e9; set s1_max -1e9; set s1_min_p ""; set s1_max_p ""
foreach p [get_pins reg_slot0_b*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s1_min} { set s1_min $lo; set s1_min_p [get_property $p full_name] }
    if {$hi > $s1_max} { set s1_max $hi; set s1_max_p [get_property $p full_name] }
}
puts [format "S1 %.2f %.2f %s %s" $s1_min $s1_max $s1_min_p $s1_max_p]

# Capture path to dq_*/D (max arrival from slot0/S1 through 3:1 mux, and rslot -> 3:1 mux -> dq_*/D).
set dq_from_s1 0.0
foreach p [get_pins dq_*/D] {
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$hi > $dq_from_s1} { set dq_from_s1 $hi }
}
set rslot_max 0.0
foreach p [get_pins dq_*/D] {
    set paths [find_timing_paths -from [get_pins rslot_*/Q] -to $p -path_delay max -unconstrained]
    if {[llength $paths] > 0} {
        set a [expr {1000.0 * [[lindex $paths 0] data_arrival_time]}]
        if {$a > $rslot_max} { set rslot_max $a }
    }
}
set dq_paths [find_timing_paths -to [get_pins dq_*/D] -path_delay max -group_path_count 10]
set dq_su 0.0
foreach path $dq_paths {
    set m [expr {1000.0 * [$path margin]}]
    if {$m > $dq_su} { set dq_su $m }
}
puts [format "CAP %.2f %.2f %.2f" $dq_from_s1 $rslot_max $dq_su]

set wq_max 0.0
foreach p [get_pins wq_*/D] {
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$hi > $wq_max} { set wq_max $hi }
}
puts [format "SHELL %.2f" $wq_max]

set g0_slew 0.0
foreach p [get_pins reg_l0_*/GATE] {
    set v [lindex [$p vertices] 0]
    set sr [expr {1e12 * [$v slew rise max]}]
    set sf [expr {1e12 * [$v slew fall max]}]
    if {$sr > $g0_slew} { set g0_slew $sr }
    if {$sf > $g0_slew} { set g0_slew $sf }
}
set g1_slew 0.0
foreach p [get_pins reg_slot0_b*/GATE] {
    set v [lindex [$p vertices] 0]
    set sr [expr {1e12 * [$v slew rise max]}]
    set sf [expr {1e12 * [$v slew fall max]}]
    if {$sr > $g1_slew} { set g1_slew $sr }
    if {$sf > $g1_slew} { set g1_slew $sf }
}
puts [format "SLEW %.1f %.1f" $g0_slew $g1_slew]

# PASS 2: Closing edge (wave rise -> chop0/1/2 fall -> chop_g/B -> GATE fall).
unset_disable_timing -from B -to Y [get_cells {reg_chop0_g reg_chop1_g}]
set_disable_timing -from A -to Y [get_cells {reg_chop0_g reg_chop1_g}]
report_checks -unconstrained -path_delay min_max > /dev/null

set e0c_min 1e9; set e0c_max -1e9
foreach p [get_pins reg_l0_*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e0c_min} { set e0c_min $fo }
    if {$fx > $e0c_max} { set e0c_max $fx }
}
set e1c_min 1e9; set e1c_max -1e9
foreach p [get_pins reg_slot0_b*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e1c_min} { set e1c_min $fo }
    if {$fx > $e1c_max} { set e1c_max $fx }
}
puts [format "E0 %.2f %.2f %.2f %.2f" $e0o_min $e0o_max $e0c_min $e0c_max]
puts [format "E1 %.2f %.2f %.2f %.2f" $e1o_min $e1o_max $e1c_min $e1c_max]
"""

LATCH_CHAR_V = """module lc(input clk, input d, output q);
  sky130_fd_sc_hd__dlxtp_1 u (.GATE(clk), .D(d), .Q(q));
endmodule
"""

LATCH_CHAR_TCL = """read_liberty $::env(LIB)
read_verilog lc.v
link_design lc
create_clock -name clk -period 100 -waveform {0 50} [get_ports clk]
set_input_delay 0 -clock clk [get_ports d]
set_input_transition $::env(SLEW) [get_ports {clk d}]
set_load 0.008 [get_ports q]
report_checks -path_delay max > max.rpt
report_checks -path_delay min > min.rpt
report_pulse_width_checks -digits 5 > pw.rpt
"""


def measure_latch_limits(lib, slew_ns):
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "lc.v").write_text(LATCH_CHAR_V)
        (tdir / "run.tcl").write_text(LATCH_CHAR_TCL)
        subprocess.check_output(
            ["sta", "-no_init", "-exit", "run.tcl"], cwd=tdir, text=True,
            env={**os.environ, "LIB": str(lib), "SLEW": f"{max(0.02, min(slew_ns, 1.5)):.4f}"},
        )
        max_txt = (tdir / "max.rpt").read_text()
        min_txt = (tdir / "min.rpt").read_text()
        pw_txt = (tdir / "pw.rpt").read_text()
        m_su = re.search(r"(-?[0-9.]+)\s+[-0-9.]+\s+library setup time", max_txt)
        m_ho = re.search(r"(-?[0-9.]+)\s+[-0-9.]+\s+library hold time", min_txt)
        m_pw = re.search(r"\(high\)\s+([0-9.]+)", pw_txt)
        su = max(0.0, -float(m_su.group(1)) * 1000.0) if m_su else 80.0
        ho = max(0.0, float(m_ho.group(1)) * 1000.0) if m_ho else 0.0
        pw = float(m_pw.group(1)) * 1000.0 if m_pw else 200.0
        return su, ho, pw


def evaluate_corner(macro_dir, lib, spef, ocv=0.05, unc_ps=20.0):
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        (tdir / "run.tcl").write_text(STA_TCL)
        p = subprocess.run(
            ["sta", "-no_init", "-exit", "run.tcl"], cwd=tdir, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env={**os.environ, "LIB": str(lib),
                 "VERILOG": str(macro_dir / "routed.v"), "SPEF": str(spef)},
        )
        if p.returncode:
            raise RuntimeError(f"STA failed on {lib.name}:\n{p.stdout[-1500:]}")
        vals = {}
        for line in p.stdout.splitlines():
            parts = line.split()
            if parts and parts[0] in ("CLK", "S0", "E0", "S1", "E1", "CAP", "SHELL", "SLEW"):
                vals[parts[0]] = parts[1:]

    lck_min, lck_max, dck_min, dck_max = map(float, vals["CLK"])
    s0_min, s0_max = float(vals["S0"][0]), float(vals["S0"][1])
    e0o_min, e0o_max, e0c_min, e0c_max = map(float, vals["E0"])
    s1_min, s1_max = float(vals["S1"][0]), float(vals["S1"][1])
    e1o_min, e1o_max, e1c_min, e1c_max = map(float, vals["E1"])
    dq_from_s1, rslot_max, dq_su = map(float, vals["CAP"])
    wq_max = float(vals["SHELL"][0])
    g0_slew, g1_slew = map(float, vals["SLEW"])

    lt_su, lt_ho, lt_min_pw = measure_latch_limits(lib, max(g0_slew, g1_slew) / 1000.0)
    # Delays relative to common internal clock root clk_int (cancels clk_root insertion!).
    s0_min_rel = s0_min - lck_min
    s0_max_rel = s0_max - lck_min
    e0o_min_rel = e0o_min - lck_max
    e0o_max_rel = e0o_max - lck_min
    e0c_min_rel = e0c_min - lck_max
    e0c_max_rel = e0c_max - lck_min
    s1_min_rel = s1_min - lck_min
    s1_max_rel = s1_max - lck_min
    e1o_min_rel = e1o_min - lck_max
    e1o_max_rel = e1o_max - lck_min
    e1c_min_rel = e1c_min - lck_max
    e1c_max_rel = e1c_max - lck_min
    dq_s1_rel = dq_from_s1 - lck_min
    rslot_rel = rslot_max - dck_min
    wq_rel = wq_max - lck_min

    # Pulse width at latch GATE pins: closing minus opening.
    w_e0 = e0c_min - e0o_max
    w_e1 = e1c_min - e1o_max
    pw0_margin = w_e0 * (1 - ocv) - lt_min_pw
    pw1_margin = w_e1 * (1 - ocv) - lt_min_pw

    # T-independent setup checks (replica must close AFTER worst-case data arrival!):
    s0_setup_margin = e0c_min_rel * (1 - ocv) - (s0_max_rel * (1 + ocv) + lt_su + unc_ps)
    s1_setup_margin = e1c_min_rel * (1 - ocv) - (s1_max_rel * (1 + ocv) + lt_su + unc_ps)

    # One-sided period lower bounds (ZERO upper bound on T!):
    t_b0_hold = e0c_max_rel * (1 + ocv) - s0_min_rel * (1 - ocv) + lt_ho + unc_ps
    t_b1_hold = e1c_max_rel * (1 + ocv) - s1_min_rel * (1 - ocv) + lt_ho + unc_ps
    t_cap3_data = (dq_s1_rel * (1 + ocv) + dq_su + unc_ps) / 3.0
    t_cap3_close = (e1c_max_rel * (1 + ocv) + max(0.0, dq_s1_rel - s1_max_rel) * (1 + ocv) + dq_su + unc_ps) / 3.0
    t_rslot = rslot_rel * (1 + ocv) + dq_su + unc_ps
    t_shell = wq_rel * (1 + ocv) + dq_su + unc_ps
    # Spine half-period width check: T/2 must cleanly exceed local chopper width + margin.
    t_spine = 2.0 * max(w_e0, w_e1) * (1 + ocv) + 2.0 * unc_ps
    t_min = max(t_b0_hold, t_b1_hold, t_cap3_data, t_cap3_close, t_rslot, t_shell, t_spine)

    # 3-slot capture hold (T-independent!): launch n+3 opens slot at (n+3)*T + e1o_min_rel.
    cap3_hold_margin = e1o_min_rel * (1 - ocv) - (unc_ps + 50.0)
    pipe2_t = s0_max_rel * (1 + ocv) + dq_su + unc_ps

    passed = all(m > 0 for m in (s0_setup_margin, s1_setup_margin, pw0_margin, pw1_margin, cap3_hold_margin))
    return dict(
        corner=lib.stem.removeprefix("sky130_fd_sc_hd__"),
        passed=passed,
        clk_skew_ps=round(max(lck_max, dck_max) - min(lck_min, dck_min), 2),
        s0_min_ps=round(s0_min_rel, 1),
        s0_max_ps=round(s0_max_rel, 1),
        e0_open_ps=round(e0o_min_rel, 1),
        e0_close_ps=round(e0c_min_rel, 1),
        w_e0_ps=round(w_e0, 1),
        s1_min_ps=round(s1_min_rel, 1),
        s1_max_ps=round(s1_max_rel, 1),
        e1_open_ps=round(e1o_min_rel, 1),
        e1_close_ps=round(e1c_min_rel, 1),
        w_e1_ps=round(w_e1, 1),
        dlxtp_min_pw_ps=round(lt_min_pw, 1),
        s0_setup_margin_ps=round(s0_setup_margin, 1),
        s1_setup_margin_ps=round(s1_setup_margin, 1),
        pw0_margin_ps=round(pw0_margin, 1),
        pw1_margin_ps=round(pw1_margin, 1),
        cap3_hold_margin_ps=round(cap3_hold_margin, 1),
        t_b0_hold_ps=round(t_b0_hold, 1),
        t_b1_hold_ps=round(t_b1_hold, 1),
        t_cap3_ps=round(max(t_cap3_data, t_cap3_close), 1),
        t_shell_ps=round(max(t_rslot, t_shell), 1),
        t_min_ps=round(t_min, 1),
        pipe2_t_ps=round(pipe2_t, 1),
        vs_pipe2=round(t_min / pipe2_t, 3),
        s0_pins=[vals["S0"][2], vals["S0"][3]],
        s1_pins=[vals["S1"][2], vals["S1"][3]],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("macro", type=Path)
    parser.add_argument("--ocv", type=float, default=0.05)
    parser.add_argument("--rc", type=float, nargs="+", default=[1.0])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    macro = args.macro.resolve()
    libs = sorted(LIB_DIR.glob("sky130_fd_sc_hd__*.lib"))
    spef_text = (macro / "routed.spef").read_text()

    all_rows = []
    with TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for rc in args.rc:
            spef = macro / "routed.spef" if rc == 1.0 else tdir / f"rc{rc:g}.spef"
            if rc != 1.0:
                spef.write_text(scale_spef(spef_text, rc))
            print(f"\n=== Routed ws4_pvt_macro ({macro.name}) | RC={rc:g}x | OCV=+-{args.ocv*100:.0f}% ===")
            print(f"{'Corner':17s} | {'Pass':4s} | {'S0_max':6s} {'E0_c':6s} {'S0su':6s} | {'S1_max':6s} {'E1_c':6s} {'S1su':6s} | {'W_E':5s} {'pw_m':5s} | {'Tb0h':6s} {'Tb1h':6s} {'Tcap3':6s} | {'T_min':6s} {'/p2':5s}")
            print("-" * 124)
            for lib in libs:
                row = evaluate_corner(macro, lib, spef, ocv=args.ocv)
                row["rc"] = rc
                all_rows.append(row)
                print(
                    f"{row['corner']:17s} | {'PASS' if row['passed'] else 'FAIL':4s} | "
                    f"{row['s0_max_ps']:6.0f} {row['e0_close_ps']:6.0f} {row['s0_setup_margin_ps']:6.0f} | "
                    f"{row['s1_max_ps']:6.0f} {row['e1_close_ps']:6.0f} {row['s1_setup_margin_ps']:6.0f} | "
                    f"{min(row['w_e0_ps'], row['w_e1_ps']):5.0f} {min(row['pw0_margin_ps'], row['pw1_margin_ps']):5.0f} | "
                    f"{row['t_b0_hold_ps']:6.0f} {row['t_b1_hold_ps']:6.0f} {row['t_cap3_ps']:6.0f} | "
                    f"{row['t_min_ps']:6.0f} {row['vs_pipe2']:5.3f}"
                )
    n_pass = sum(r["passed"] for r in all_rows)
    print(f"\nSummary: {n_pass}/{len(all_rows)} corner-RC cases PASSED (OCV=+-{args.ocv*100:.0f}%).")
    if args.out:
        args.out.write_text(json.dumps(all_rows, indent=2) + "\n")
    if n_pass != len(all_rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
