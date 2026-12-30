"""Full hierarchical 16-corner OpenSTA on routed ws4_m2_array4 (4x4) and ws4_m2_array8 (8x8).

Loads the full hierarchical netlist (array + ws4_m2_gen + all ws4_m2_dot macros) and all
extracted coupled SPEFs across all 16 SKY130 HD Liberty corners under +-5% OCV.
Verifies:
  - Internal surfing margins (S0 setup, S1 setup, pulse width, wtog glitch-free) across every macro
  - Real routed FF-free dot_q -> CSA / pair_add downstream setup margin inside the routed array
  - Shell FF-to-FF critical path (ff_max) across all 16 corners
  - M=2 operating band for the selected capture edge [T_lo, T_hi] across the entire routed systolic array
"""

import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ws4_pvt.sta_pvt import LIB_DIR, measure_latch_limits

STA_ARRAY_TCL = r"""
read_liberty $::env(LIB)
read_verilog $::env(GEN_V)
read_verilog $::env(DOT_V)
read_verilog $::env(TOP_V)
link_design $::env(TOP_NAME)

read_spef $::env(TOP_SPEF)
foreach g $::env(GENS) {
    read_spef -path $g $::env(GEN_SPEF)
}
foreach d $::env(DOTS) {
    read_spef -path $d $::env(DOT_SPEF)
}

create_clock -name clk -period 1000 -waveform {0 500} [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.018 [all_inputs]
set_input_transition $::env(M2_SLEW) [get_ports clk]
set_input_delay 0.0 -clock clk [get_ports {rst w_load in_valid in_first in_last w_in[*] a[*]}]
set_load 0.006 [all_outputs]

set slot $::env(M2_SLOT)
if {[llength [get_pins m_r*/reg_slot${slot}_b*/D]] != 10 * [llength $::env(DOTS)]} {
    error "Missing capture latches in slot $slot"
}
if {[llength [get_pins m_r*/reg_l0_*/D]] != $::env(M2_WIDTH) * [llength $::env(DOTS)]} {
    error "Incomplete first latch bank"
}
set_case_analysis 0 [get_ports rst]
foreach g $::env(GENS) {
    set_case_analysis 1 [get_pins "$g/u_enl/Q"]
    set_case_analysis 0 [get_pins "$g/u_ra2/X"]
    set_case_analysis $slot [get_pins "$g/gen_wtog_s/Q"]
    set_case_analysis $slot [get_pins "$g/u_rt/Q"]
}

# Measure shell FF-to-FF max path (excluding internal macro FFs).
set all_ffs [get_cells -filter "ref_name =~ *dfxtp*"]
set shell_ffs [get_cells -filter "ref_name =~ *dfxtp* && full_name !~ m_r* && full_name !~ g_*"]
set p_ff [lindex [find_timing_paths -path_delay max -from $shell_ffs -to $shell_ffs -group_count 1] 0]
set shell_ff_max [expr {1e6 - 1e12 * [$p_ff slack]}]

# PASS 1: Opening edges + datapath + real dot_q -> CSA/pair_add capture FF!
set chop_gs [get_cells {m_r*/reg_chop0_g m_r*/reg_chop1_g m_r*/reg_fc*_g g_*/gen_chopg_g}]
set_disable_timing -from B -to Y $chop_gs
report_checks -unconstrained -path_delay min_max > /dev/null

set lck_min 1e9; set lck_max -1e9
foreach p [get_pins {m_r*/u_aq_*/CLK m_r*/u_wq_*/CLK}] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $lck_min} { set lck_min $n }
    if {$x > $lck_max} { set lck_max $x }
}
set w1_fork 1e9
foreach g $::env(GENS) {
    set v [expr {1000.0 * [get_property [get_pins "$g/gen_drv_w1b/Y"] arrival_min_rise]}]
    if {$v < $w1_fork} { set w1_fork $v }
}
puts [format "CLK %.2f %.2f %.2f %.2f" $lck_min $lck_max $w1_fork $shell_ff_max]

set w0_min 1e9; set w0_max -1e9; set w1_min 1e9; set w1_max -1e9
foreach p [get_pins m_r*/reg_chop0_g/A] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $w0_min} { set w0_min $n }
    if {$x > $w0_max} { set w0_max $x }
}
foreach p [get_pins m_r*/reg_chop1_g/A] {
    set n [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set x [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$n < $w1_min} { set w1_min $n }
    if {$x > $w1_max} { set w1_max $x }
}
puts [format "WAVE %.2f %.2f %.2f %.2f" $w0_min $w0_max $w1_min $w1_max]

set s0_min 1e9; set s0_max -1e9
foreach p [get_pins m_r*/reg_l0_*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s0_min} { set s0_min $lo }
    if {$hi > $s0_max} { set s0_max $hi }
}
set e0o_min 1e9; set e0o_max -1e9
foreach p [get_pins m_r*/reg_l0_*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e0o_min} { set e0o_min $ro }
    if {$rx > $e0o_max} { set e0o_max $rx }
}
set e1o_min 1e9; set e1o_max -1e9
foreach p [get_pins m_r*/reg_slot${slot}_b*/GATE] {
    set ro [expr {1000.0 * [get_property $p arrival_min_rise]}]
    set rx [expr {1000.0 * [get_property $p arrival_max_rise]}]
    if {$ro < $e1o_min} { set e1o_min $ro }
    if {$rx > $e1o_max} { set e1o_max $rx }
}
set gate_open 1e9
foreach p [get_pins m_r*/reg_g1_gate_*/A] {
    set gate_open [expr {min($gate_open, 1000.0 * [get_property $p arrival_min_rise])}]
}
set s1_min 1e9; set s1_max -1e9
foreach p [get_pins m_r*/reg_slot${slot}_b*/D] {
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$lo < $s1_min} { set s1_min $lo }
    if {$hi > $s1_max} { set s1_max $hi }
}
# Trace the selected slot through the mux to the first shell register.
set p_csa [lindex [find_timing_paths -path_delay max -through [get_pins m_r*/reg_mux_i_*/Y] -to $shell_ffs -group_count 1] 0]
set csa_arr [expr {1e12 * [$p_csa data_arrival_time]}]
puts [format "S0 %.2f %.2f" $s0_min $s0_max]
puts [format "S1 %.2f %.2f" $s1_min $s1_max]
puts [format "CSA %.2f" $csa_arr]

set g_slew 0.0
foreach p [get_pins [list m_r*/reg_l0_*/GATE m_r*/reg_slot${slot}_b*/GATE]] {
    set v [lindex [$p vertices] 0]
    set sr [expr {1e12 * [$v slew rise max]}]
    set sf [expr {1e12 * [$v slew fall max]}]
    if {$sr > $g_slew} { set g_slew $sr }
    if {$sf > $g_slew} { set g_slew $sf }
}
puts [format "SLEW %.1f" $g_slew]

# Extra compressor latches are timed relative to the same launch as E0.
if {$::env(M2_FRONT)} {
    foreach j {0 1} expected {47 22} {
        set ps [get_pins m_r*/reg_front${j}_*/D]
        if {[llength $ps] != $expected * [llength $::env(DOTS)]} {error "Bad bank $j"}
        set dmin($j) 1e9
        set dmax($j) -1e9
        set rise($j) -1e9
        set fslew($j) 0
        foreach p $ps {
            set dmin($j) [expr {min($dmin($j), 1000*[get_property $p arrival_min_rise], 1000*[get_property $p arrival_min_fall])}]
            set dmax($j) [expr {max($dmax($j), 1000*[get_property $p arrival_max_rise], 1000*[get_property $p arrival_max_fall])}]
        }
        foreach p [get_pins m_r*/reg_front${j}_*/GATE] {
            set rise($j) [expr {max($rise($j), 1000*[get_property $p arrival_max_rise])}]
            set v [lindex [$p vertices] 0]
            set fslew($j) [expr {max($fslew($j), 1e12*[$v slew rise max])}]
        }
    }
}

# PASS 2: Closing edges + wtog check
unset_disable_timing -from B -to Y $chop_gs
set_disable_timing -from A -to Y $chop_gs
report_checks -unconstrained -path_delay min_max > /dev/null

set e0c_min 1e9; set e0c_max -1e9
foreach p [get_pins m_r*/reg_l0_*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e0c_min} { set e0c_min $fo }
    if {$fx > $e0c_max} { set e0c_max $fx }
}
set e1c_min 1e9; set e1c_max -1e9
foreach p [get_pins m_r*/reg_slot${slot}_b*/GATE] {
    set fo [expr {1000.0 * [get_property $p arrival_min_fall]}]
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fo < $e1c_min} { set e1c_min $fo }
    if {$fx > $e1c_max} { set e1c_max $fx }
}
if {$::env(M2_FRONT)} {
    foreach j {0 1} {
        set minclose 1e9
        set maxclose -1e9
        foreach p [get_pins m_r*/reg_front${j}_*/GATE] {
            set minclose [expr {min($minclose, 1000*[get_property $p arrival_min_fall])}]
            set maxclose [expr {max($maxclose, 1000*[get_property $p arrival_max_fall])}]
            set v [lindex [$p vertices] 0]
            set fslew($j) [expr {max($fslew($j), 1e12*[$v slew fall max])}]
        }
        puts "FRONT$j $dmin($j) $dmax($j) $rise($j) $minclose $maxclose $fslew($j)"
    }
}
set e1b_fall_max -1e9
foreach p [get_pins m_r*/reg_g1_gate_*/A] {
    set fx [expr {1000.0 * [get_property $p arrival_max_fall]}]
    if {$fx > $e1b_fall_max} { set e1b_fall_max $fx }
}
foreach g $::env(GENS) {
    unset_case_analysis [get_pins "$g/gen_wtog_s/Q"]
    set_disable_timing -from D -to Q [get_cells "$g/gen_wtog_s"]
}
report_checks -unconstrained -path_delay min_max > /dev/null
set wtog_min 1e9
set wtog_max -1e9
foreach p [get_pins m_r*/reg_g1_gate_*/B] {
    set hi [expr {1000.0 * max([get_property $p arrival_max_rise], [get_property $p arrival_max_fall])}]
    if {$hi > $wtog_max} { set wtog_max $hi }
    set lo [expr {1000.0 * min([get_property $p arrival_min_rise], [get_property $p arrival_min_fall])}]
    if {$lo < $wtog_min} { set wtog_min $lo }
}
puts [format "E0 %.2f %.2f %.2f %.2f" $e0o_min $e0o_max $e0c_min $e0c_max]
puts [format "E1 %.2f %.2f %.2f %.2f" $e1o_min $e1o_max $e1c_min $e1c_max]
puts [format "WTOG %.2f %.2f %.2f %.2f" $e1b_fall_max $wtog_min $wtog_max $gate_open]
"""


def schedule(root):
    # Count periods from the last registered launch before the pulse banks.
    config = Path(root) / "fast.json"
    spec = json.loads(config.read_text()) if config.exists() else {}
    cycles = spec.get("capture_cycles", 3)
    variant = spec.get("variant")
    if cycles not in (3, 5):
        raise ValueError("The slot selector expects capture after three or five periods")
    return cycles, 16 if variant == "tree" else 15, variant == "pulse"


def run_array_sta(v_dir, arr_dir, size, ocv=0.05, out_json=None, *, slot=0, fast=False, libraries=None):
    v_dir = Path(v_dir).resolve()
    arr_dir = Path(arr_dir).resolve()
    cycles, width, front = schedule(v_dir)
    top_name = "ws4_m2_array4" if size == 4 else "ws4_m2_array8"
    gens = ["g_0"] if size == 4 else ["g_0", "g_1", "g_2", "g_3"]
    dots = ([f"m_r0_c{c}" for c in range(4)] if size == 4
            else [f"m_r{r}_c{c}" for r in range(2) for c in range(8)])

    libs = libraries or sorted(LIB_DIR.glob("sky130_fd_sc_hd__*.lib"))
    rows = []
    print(f"\n=== Hierarchical 16-Corner STA: {top_name} ({arr_dir.name}) | OCV=+-{ocv*100:.0f}% ===")
    print(f"{'Corner':17s} | {'Pass':4s} | {'ckSkw':5s} | {'ffMax':6s} | {'S0su':6s} {'S1su':6s} | {'pw_m':5s} {'wt_m':5s} | {'[T_lo .. T_hi]':17s} {'Band':5s}")
    print("-" * 114)
    if slot not in (0, 1):
        raise ValueError("M2 has exactly two capture slots")
    for lib in libs:
        with TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / "run.tcl").write_text(STA_ARRAY_TCL)
            p = subprocess.run(
                ["sta", "-no_init", "-exit", "run.tcl"], cwd=tdir, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                env={
                    **os.environ,
                    "LIB": str(lib),
                    "M2_SLOT": str(slot), "M2_WIDTH": str(width), "M2_FRONT": str(int(front)),
                    "M2_SLEW": "0.100" if fast else "0.018",
                    "TOP_NAME": top_name,
                    "GENS": " ".join(gens),
                    "DOTS": " ".join(dots),
                    "GEN_V": str(v_dir / "gen/routed.v"),
                    "DOT_V": str(v_dir / "dot/routed.v"),
                    "TOP_V": str(arr_dir / "routed.v"),
                    "GEN_SPEF": str(v_dir / "gen/routed.spef"),
                    "DOT_SPEF": str(v_dir / "dot/routed.spef"),
                    "TOP_SPEF": str(arr_dir / "routed.spef"),
                },
            )
            if p.returncode or "Error:" in p.stdout:
                raise RuntimeError(f"STA failed on {top_name} {lib.name}:\n{p.stdout[-1200:]}")
            vals = {}
            for line in p.stdout.splitlines():
                parts = line.split()
                if parts and parts[0] in ("CLK", "WAVE", "S0", "E0", "S1", "E1", "CSA", "SLEW", "WTOG", "FRONT0", "FRONT1"):
                    vals[parts[0]] = [float(x) for x in parts[1:]]

        lck_min, lck_max, w1_fork, ff_max = vals["CLK"]
        w0_min, w0_max, w1_min, w1_max = vals["WAVE"]
        s0_min, s0_max = vals["S0"]
        e0o_min, e0o_max, e0c_min, e0c_max = vals["E0"]
        s1_min, s1_max = vals["S1"]
        e1o_min, e1o_max, e1c_min, e1c_max = vals["E1"]
        csa_arr, = vals["CSA"]
        g_slew, = vals["SLEW"]
        e1b_fall_max, wtog_min, wtog_max, gate_open = vals["WTOG"]

        lt_su, lt_ho, lt_min_pw = measure_latch_limits(lib, g_slew / 1000.0)
        unc_ps = 20.0
        s0_min_r, s0_max_r = s0_min - lck_min, s0_max - lck_min
        e0o_min_r, e0c_min_r, e0c_max_r = e0o_min - lck_max, e0c_min - lck_max, e0c_max - lck_min
        s1_min_r, s1_max_r = s1_min - lck_min, s1_max - lck_min
        e1o_min_r, e1c_min_r, e1c_max_r = e1o_min - lck_max, e1c_min - lck_max, e1c_max - lck_min
        csa_arr_r = csa_arr - lck_min

        w_e0 = (e0c_min - e0o_max) + (w0_max - w0_min)
        w_e1 = (e1c_min - e1o_max) + (w1_max - w1_min)
        if fast:
            # Use the earliest closing and latest opening across all sinks.
            w_e0 = e0c_min - e0o_max
            w_e1 = e1c_min - e1o_max
        pw_m = min(w_e0, w_e1) * (1 - ocv) - lt_min_pw
        wtog_m = (wtog_min - w1_fork) * (1 - ocv) - (e1b_fall_max - w1_fork) * (1 + ocv)
        s0_su_m = e0c_min_r * (1 - ocv) - (s0_max_r * (1 + ocv) + lt_su + unc_ps)
        s1_su_m = e1c_min_r * (1 - ocv) - (s1_max_r * (1 + ocv) + lt_su + unc_ps)

        t_b0_ho = e0c_max_r * (1 + ocv) - s0_min_r * (1 - ocv) + lt_ho + unc_ps
        t_b1_ho = e1c_max_r * (1 + ocv) - s1_min_r * (1 - ocv) + lt_ho + unc_ps
        # Keep the original latch-based setup estimate alongside the FF audit.
        t_capture = (csa_arr_r * (1 + ocv) + lt_su + unc_ps) / cycles
        t_lo = max(t_b0_ho, t_b1_ho, t_capture, ff_max * (1 + ocv) + unc_ps)
        if fast:
            # Both polarities of the write pointer must settle before the next
            # local pulse reaches the slot gates. Both edges start at wave1.
            next_select = ((wtog_max - w1_fork) * (1 + ocv)
                           - (gate_open - w1_fork) * (1 - ocv) + unc_ps)
            t_lo = max(t_lo, next_select)
        t_hi = (e1o_min_r * (1 - ocv) - (unc_ps + 50.0)) / (cycles - 2)
        extra = []
        if front:
            for j in range(2):
                lo, hi, opened, close_min, close_max, slew = vals[f"FRONT{j}"]
                if not (0 < lo <= hi < 1e6 and 0 < opened < close_max < 1e6):
                    raise ValueError(f"Invalid arrival in front bank {j}")
                su, ho, pw = measure_latch_limits(lib, slew / 1000)
                setup = (close_min - lck_max)*(1-ocv) - (hi - lck_min)*(1+ocv) - su - unc_ps
                hold = (close_max - lck_min)*(1+ocv) - (lo - lck_min)*(1-ocv) + ho + unc_ps
                pulse = (close_min - opened)*(1-ocv) - pw
                t_lo = max(t_lo, hold)
                extra.append(dict(setup_ps=setup, hold_floor_ps=hold, pulse_margin_ps=pulse,
                                  data_ps=[lo-lck_min, hi-lck_min], close_ps=close_max-lck_min))
        band = t_hi / t_lo if t_lo > 0 else 0.0
        passed = all(m > 0 for m in (s0_su_m, s1_su_m, pw_m, wtog_m)) and (t_hi > t_lo * 1.15)
        passed = passed and all(min(b["setup_ps"], b["pulse_margin_ps"]) > 0 for b in extra)
        row = dict(
            corner=lib.stem.removeprefix("sky130_fd_sc_hd__"),
            passed=passed,
            clk_skew_ps=round(lck_max - lck_min, 1),
            shell_ff_max_ps=round(ff_max, 1),
            csa_arr_ps=round(csa_arr_r, 1),
            s0_su_m_ps=round(s0_su_m, 1),
            s1_su_m_ps=round(s1_su_m, 1),
            pw_m_ps=round(pw_m, 1),
            wtog_m_ps=round(wtog_m, 1),
            t_lo_ps=round(t_lo, 1),
            t_hi_ps=round(t_hi, 1),
            band_ratio=round(band, 3),
        )
        if fast:
            if cycles != 3:
                row.update(capture_cycles=cycles, front=extra)
            row.update(slot=slot, next_select_ps=round(next_select, 1), bank0_hold_ps=round(t_b0_ho, 1),
                       bank1_hold_ps=round(t_b1_ho, 1), capture_ps=round(t_capture, 1),
                       earliest_data_ps=[round(s0_min_r, 1), round(s1_min_r, 1)],
                       latest_data_ps=[round(s0_max_r, 1), round(s1_max_r, 1)],
                       latest_close_ps=[round(e0c_max_r, 1), round(e1c_max_r, 1)])
        rows.append(row)
        print(
            f"{row['corner']:17s} | {'PASS' if passed else 'FAIL':4s} | {row['clk_skew_ps']:5.1f} | "
            f"{row['shell_ff_max_ps']:6.0f} | {row['s0_su_m_ps']:6.0f} {row['s1_su_m_ps']:6.0f} | "
            f"{row['pw_m_ps']:5.0f} {row['wtog_m_ps']:5.0f} | "
            f"[{row['t_lo_ps']:6.0f} .. {row['t_hi_ps']:6.0f}] {row['band_ratio']:4.2f}x",
            flush=True,
        )
    n_pass = sum(r["passed"] for r in rows)
    print(f"Summary ({top_name}): {n_pass}/{len(rows)} corners PASSED (OCV=+-{ocv*100:.0f}%).", flush=True)
    if out_json:
        Path(out_json).write_text(json.dumps(rows, indent=2) + "\n")
    return n_pass, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v_dir", type=Path)
    parser.add_argument("arr_dir", type=Path)
    parser.add_argument("--size", type=int, choices=(4, 8), required=True)
    parser.add_argument("--ocv", type=float, default=0.05)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    n_pass, n_tot = run_array_sta(args.v_dir, args.arr_dir, args.size, ocv=args.ocv, out_json=args.out)
    if n_pass != n_tot:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
