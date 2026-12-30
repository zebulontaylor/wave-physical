# Zero port delays report the setup and hold aperture at the external pins.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns -capacitance pF
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_propagated_clock [all_clocks]
set_input_transition 0.1 [all_inputs]
if {$env(LOADED_TILE)} {source transitions.tcl}
set_load 0.003 [all_outputs]
set sync [get_ports {in_valid out_ready rst result*}]
set_input_delay -clock clk 0 $sync
set_output_delay -clock clk 0 [all_outputs]
if {$env(PERCENT) > 0} {
    set_timing_derate -early [expr {1 - $env(PERCENT)/100.0}]
    set_timing_derate -late [expr {1 + $env(PERCENT)/100.0}]
}
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_check_types -min_period -digits 7 -no_line_splits > period.rpt
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
set regs [all_registers -data_pins]
report_checks -from [all_registers] -to $regs -path_delay min_max -digits 6 \
    -fields {slew cap} -format full_clock_expanded > critical.rpt
report_checks -from [get_ports result*] -to $regs -path_delay min_max -digits 6 \
    -fields {slew cap} -format full_clock_expanded > result.rpt
report_checks -to [all_outputs] -path_delay min_max -group_path_count 20 -digits 6 \
    -fields {slew cap} -format full_clock_expanded > outputs.rpt
set fp [open paths.tsv w]
puts $fp "group\tpin\tsense\tedge\tslack_ps"
proc record {group start end} {
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -from $start -${edge}_to $end -path_delay $sense \
                           -endpoint_path_count 1 -group_path_count [llength $end]]
            foreach path $paths {
                set pin [get_property [get_property $path endpoint] full_name]
                puts $::fp [join [list $group $pin $sense $edge [expr {1e12 * [$path slack]}]] "\t"]
            }
        }
    }
}
record reg [all_registers] $regs
record out [all_registers] [all_outputs]
foreach port $sync {
    record [get_property $port full_name] $port $regs
}
close $fp
foreach port [get_ports result*] {
    report_net -digits 6 [get_property $port full_name] >> result_loads.rpt
}
