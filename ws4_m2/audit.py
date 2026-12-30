"""Check routed 4×4 register paths and both M=2 slots for the configured capture edge.

This supplements sta_array.py. It covers register timing in streaming mode.
Pulse generation, latch input timing and the external interface need separate checks.
"""

import argparse
import json
import math
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ws4_pvt.sta_pvt import LIB_DIR


STA = r"""
read_liberty $env(LIB)
foreach block {gen dot} { read_verilog [file join $env(ROOT) $block routed.v] }
read_verilog [file join $env(ARRAY) routed.v]
link_design ws4_m2_array4
read_spef [file join $env(ARRAY) routed.spef]
read_spef -path g_0 [file join $env(ROOT) gen routed.spef]
foreach col {0 1 2 3} {
    read_spef -path m_r0_c$col [file join $env(ROOT) dot routed.spef]
}

# Keep the reference edges far apart so that the clock paths to the latch
# openings can be measured independently of the operating period.
set_cmd_units -time ns
create_clock -name clk -period 100 [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_load 0.006 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]
set_timing_derate -early [expr {1.0 - $env(OCV)}]
set_timing_derate -late [expr {1.0 + $env(OCV)}]
set_case_analysis 0 [get_ports rst]
set_case_analysis 1 [get_pins g_0/u_enl/Q]
set_case_analysis 0 [get_pins g_0/u_ra2/X]
set_disable_timing -from B -to Y [get_cells {m_r*/reg_chop0_g m_r*/reg_chop1_g m_r*/reg_fc*_g g_0/gen_chopg_g}]

proc measure {group args} {
    foreach sense {max min} {
        set paths [find_timing_paths {*}$args -path_delay $sense -sort_by_slack -group_path_count 1]
        if {![llength $paths]} { error "Missing $group $sense paths" }
        set path [lindex $paths 0]
        set row [list PATH $group $sense]
        foreach property {startpoint endpoint} {
            lappend row [get_property [get_property $path $property] full_name]
        }
        foreach property {data_arrival_time target_clk_delay margin slack} {
            lappend row [expr {1e12 * [$path $property]}]
        }
        puts [join $row "\t"]
    }
}

set ffs [get_cells -hierarchical -filter {ref_name =~ *dfxtp*} *]
set shell [get_cells -filter {ref_name =~ *dfxtp*} *]
set dots [get_cells -filter {ref_name =~ *dfxtp*} m_r0_c*/*]
set weights [get_cells m_r0_c*/u_wq_*]
set mux [get_pins m_r0_c*/reg_mux_i_*/Y]
if {[llength $weights] != 64 || [llength $mux] != 40} { error "Incomplete 4x4 dot hierarchy" }

# Isolate ordinary flop paths from data borrowing through pulse latches.
set slots [get_cells m_r0_c*/reg_slot*_b*]
set_disable_timing -from D -to Q $slots
measure all_ff -from $ffs -to $ffs
measure shell -from $shell -to $shell
measure dot -from $dots -to $dots
measure weight -from $weights -to $weights
measure rtog -from [get_cells g_0/u_rt] -through $mux -to $shell
unset_disable_timing -from D -to Q $slots

# Include any borrowed data delay on the enabled path. The read selector's
# own single-cycle path was measured above with its value unconstrained.
set selectors [get_pins {g_0/gen_wtog_s/Q g_0/u_rt/Q}]
foreach slot {0 1} {
    set_case_analysis $slot $selectors
    set outputs [get_pins m_r0_c*/reg_slot${slot}_b*/Q]
    if {[llength $outputs] != 40} { error "Incomplete slot $slot" }
    measure slot$slot -through $outputs -through $mux -to $shell
    unset_case_analysis $selectors
}
"""


def parse_paths(output, period_ps, capture_cycles=3):
    """Convert OpenSTA's single-cycle reference checks to operating slacks."""
    groups = {name: {} for name in ("all_ff", "shell", "dot", "weight", "rtog", "slot0", "slot1")}
    for line in output.splitlines():
        if not line.startswith("PATH\t"):
            continue
        _, group, sense, start, end, *values = line.split("\t")
        arrival, capture, margin, slack = map(float, values)
        if not all(math.isfinite(x) for x in (arrival, capture, margin, slack)):
            raise ValueError(f"Invalid path timing {line}")
        slot = group.startswith("slot")
        path = dict(start=start, end=end, arrival_ps=arrival, capture_clock_ps=capture,
                    library_check_ps=margin)
        if sense == "max":
            # OpenSTA includes the destination clock, setup, uncertainty and
            # common clock path correction in slack at the 100 ns reference.
            cycles = capture_cycles if slot else 1
            required = 100_000 - slack
            path.update(min_period_ps=required / cycles, slack_ps=cycles * period_ps - required)
            groups[group]["setup"] = path
        elif sense == "min":
            # Reuse occurs at n+2, even for a longer wave pipeline.
            if slot:
                path["max_period_ps"] = slack / (capture_cycles - 2)
                slack -= period_ps * (capture_cycles - 2)
            path["slack_ps"] = slack
            groups[group]["hold"] = path
    for name, checks in groups.items():
        if set(checks) != {"setup", "hold"}:
            raise ValueError(f"Missing setup or hold path for {name}")
    return groups


def audit(args, lib):
    with TemporaryDirectory() as tmp:
        Path(tmp, "audit.tcl").write_text(STA)
        result = subprocess.run(
            ["sta", "-no_init", "-exit", "audit.tcl"], cwd=tmp,
            env={**os.environ, "ROOT": str(args.root.resolve()), "ARRAY": str(args.array.resolve()),
                 "LIB": str(lib), "OCV": str(args.ocv)},
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
    if result.returncode or "Error:" in result.stdout:
        raise RuntimeError(f"{lib.name} audit failed\n{result.stdout[-2000:]}")
    from ws4_m2.sta_array import schedule
    cycles, _, _ = schedule(args.root)
    groups = parse_paths(result.stdout, args.period_ps, cycles)
    setup = min(checks["setup"]["slack_ps"] for checks in groups.values())
    hold = min(checks["hold"]["slack_ps"] for checks in groups.values())
    lo = max(checks["setup"]["min_period_ps"] for checks in groups.values())
    hi = min(groups[name]["hold"]["max_period_ps"] for name in ("slot0", "slot1"))
    return dict(corner=lib.stem.removeprefix("sky130_fd_sc_hd__"), period_ps=args.period_ps,
                ocv=args.ocv, uncertainty_ps=20, setup_floor_ps=lo, overwrite_ceiling_ps=hi,
                worst_setup_slack_ps=setup, worst_hold_slack_ps=hold,
                passed=setup >= 0 and hold >= 0, groups=groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("array", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tt", action="store_true", help="Check only TT, 25 °C, 1.80 V")
    parser.add_argument("--period-ps", type=float, default=1500)
    parser.add_argument("--ocv", type=float, default=0.05)
    args = parser.parse_args()
    if not 0 <= args.ocv < 1 or not 0 < args.period_ps < math.inf:
        parser.error("Expected 0 <= ocv < 1 and a positive finite period")
    pattern = "sky130_fd_sc_hd__tt_025C_1v80.lib" if args.tt else "sky130_fd_sc_hd__*.lib"
    libs = sorted(LIB_DIR.glob(pattern))
    if len(libs) != (1 if args.tt else 16):
        raise ValueError(f"Unexpected Liberty set in {LIB_DIR} ({len(libs)} files)")
    rows = []
    for lib in libs:
        row = audit(args, lib)
        rows.append(row)
        print(f"{row['corner']:17s} setup {row['worst_setup_slack_ps']:8.1f} ps  "
              f"hold {row['worst_hold_slack_ps']:8.1f} ps  "
              f"setup floor {row['setup_floor_ps']:8.1f} ps  "
              f"overwrite ceiling {row['overwrite_ceiling_ps']:8.1f} ps", flush=True)
    args.out.write_text(json.dumps(rows, indent=2, allow_nan=False) + "\n")
    if not all(row["passed"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
