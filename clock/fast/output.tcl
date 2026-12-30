# Time the extracted driver, then apply its arrival and slew to one
# Liberty receiver per output. External load includes the D pin.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns -capacitance pF
create_clock -period 10 [get_ports $env(CLK)]
read_spef $env(SPEF)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_propagated_clock [all_clocks]
set_input_transition 0.1 [all_inputs]
set_load 0.003 [all_outputs]
set_output_delay -clock $env(CLK) 0 [all_outputs]
set_timing_derate -early [expr {1.0 - $env(PERCENT)/100.0}]
set_timing_derate -late [expr {1.0 + $env(PERCENT)/100.0}]
report_checks -to [all_outputs] -path_delay min_max -group_path_count 8 \
    -fields {slew cap} -digits 6 -format full_clock_expanded > outputs.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
if {$env(TOP) eq "small_hd_wave"} {
    set pin [get_pins _32_/CLK]
    set fp [open $env(LOCAL) w]
    puts $fp "[get_property $pin arrival_min_rise] [get_property $pin arrival_max_rise] [get_property $pin slew_max_rise] [get_property $pin slew_max_fall]"
    close $fp
    report_pulse_width_checks -digits 7 -no_line_splits > local_pulse.rpt
}
foreach port [all_outputs] {
    set name [get_property $port full_name]
    if {$name eq "drained"} {continue}
    lappend names $name
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -${edge}_to $port -path_delay $sense]
            if {[llength $paths] != 1} {error "incomplete $name arrival"}
            set arrival($name,$sense,$edge) [expr {1e9 * [[lindex $paths 0] data_arrival_time]}]
            set slew($name,$sense,$edge) [get_property $port slew_${sense}_${edge}]
        }
    }
}

read_verilog $env(SINK)
link_design sink
create_clock -period 10 [get_ports clk]
set fp [open $env(LOCAL) r]
lassign [gets $fp] early late rise fall
close $fp
set_input_transition -rise $rise [get_ports clk]
set_input_transition -fall $fall [get_ports clk]
set_propagated_clock [all_clocks]
set fp [open sink.tsv w]
puts $fp "group\tpin\tsense\tedge\tslack_ps"
foreach name $names {
    foreach sense {min max} {
        foreach edge {rise fall} {
            set_input_delay -clock clk -$sense -$edge $arrival($name,$sense,$edge) [get_ports d]
            set_input_transition -$sense -$edge $slew($name,$sense,$edge) [get_ports d]
        }
    }
    report_checks -path_delay min_max -fields {slew cap} -digits 6 >> sink.rpt
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -${edge}_to [get_pins receiver/D] -path_delay $sense]
            set path [lindex $paths 0]
            if {[llength $paths] != 1 ||
                abs(1e9 * [$path data_arrival_time] - $arrival($name,$sense,$edge)) > 0.00001} {
                error "unexpected consumer delay at $name"
            }
            puts $fp [join [list reg $name $sense $edge [expr {1e12 * [$path slack]}]] "\t"]
        }
    }
}
close $fp
report_pulse_width_checks -digits 7 -no_line_splits > sink_pulse.rpt
