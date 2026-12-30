read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
set_input_transition 0.1 [get_ports clk]
set_propagated_clock [all_clocks]
report_parasitic_annotation -report_unannotated > parasitics.rpt
report_check_types -max_slew -max_capacitance -max_fanout -min_period -violators > limits.rpt
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
write_sdf -no_timestamp -include_typ -digits 7 arcs.sdf

# Pin arrivals omit the launch cycle index. For a falling source the
# reference edge still includes half the 10 ns period.
set fp [open arrivals.tsv w]
foreach pin [get_pins -of_objects [get_cells *]] {
    set row [list [get_property $pin full_name]]
    foreach sense {min max} {
        foreach edge {rise fall} {
            lappend row [get_property $pin arrival_${sense}_$edge]
        }
    }
    puts $fp [join $row "\t"]
}
close $fp

set fp [open caps.tsv w]
foreach net [get_nets {clk clknet*}] {
    puts $fp "[get_property $net full_name]\t[expr {1e15 * [$net capacitance [sta::cmd_corner] max]}]"
}
close $fp
