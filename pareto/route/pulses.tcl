read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_input_transition 0.1 [get_ports clk]
set_propagated_clock [all_clocks]
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
set fp [open edges.tsv w]
puts $fp "pin\trise_ns\tfall_ns\trise_slew_ns\tfall_slew_ns"
foreach pin [all_registers -clock_pins] {
    puts $fp [join [list [get_property $pin full_name] \
        [get_property $pin arrival_max_rise] [get_property $pin arrival_max_fall] \
        [get_property $pin slew_max_rise] [get_property $pin slew_max_fall]] "\t"]
}
close $fp
