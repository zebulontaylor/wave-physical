read_liberty $env(LIB)
if {$env(RELAY_LIB) ne ""} {
    read_liberty $env(RELAY_LIB)
}
read_verilog $env(NETLIST)
link_design ws4_array
set_cmd_units -time ns -capacitance pf
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
create_clock -name clk -period [expr {0.001 * $env(PERIOD_PS)}] [get_ports clk]
set_propagated_clock [get_clocks clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.1 [get_ports clk]
if {$env(RELAY_LIB) ne ""} {
    set_input_transition 0.024 [get_ports {fast* eval*}]
}
set_load 0.006 [all_outputs]

if {$env(MODE) eq "sdf"} {
    write_sdf -no_timestamp -include_typ -digits 6 raw.sdf
} else {
    source activity.tcl
    report_activity_annotation -report_unannotated -report_annotated > coverage.rpt
    report_power -digits 8 > power.rpt
    report_power -instances [get_cells *] -digits 8 > instances.rpt
    set fp [open caps.tsv w]
    foreach pin [get_pins -of_objects [get_cells *] -filter "direction == output"] {
        foreach net [get_nets -quiet -of_objects $pin] {
            if {$net eq "NULL"} {continue}
            puts $fp "[get_property $pin full_name]\t[$net capacitance [sta::cmd_corner] max]"
        }
    }
    close $fp
}
