# Time the tile outputs with the external capacitance of the receiving FIFO.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns -capacitance pF
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_propagated_clock [all_clocks]
set_input_transition 0.1 [get_ports clk]
set_output_delay -clock clk 0 [all_outputs]
source loads.tcl
if {$env(PERCENT) > 0} {
    set_timing_derate -early [expr {1 - $env(PERCENT)/100.0}]
    set_timing_derate -late [expr {1 + $env(PERCENT)/100.0}]
}
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
foreach sense {min max} {
    foreach edge {rise fall} {
        report_checks -from [all_registers] -${edge}_to [all_outputs] -path_delay $sense \
            -digits 8 -fields {slew cap} -format full_clock_expanded -group_path_count 40 \
            -endpoint_path_count 1 > $sense-$edge.rpt
    }
}
