read_liberty $env(LIB)
read_verilog routed.v
link_design dot4csa_wave
set_cmd_units -time ns
read_spef routed.spef
create_clock -period $env(PERIOD) [get_ports clk]
set_input_transition 0.1 [get_ports clk]
set_propagated_clock [all_clocks]
if {[file exists injection.tcl]} {
    source injection.tcl
}
report_parasitic_annotation -report_unannotated > parasitics.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
report_checks -to [get_pins {_510_/D _511_/D}] -path_delay min_max \
    -fields {capacitance slew} -format full_clock_expanded -digits 6 \
    -group_path_count 4 -endpoint_path_count 2 > high.rpt
if {[file exists injection.tcl]} {
    set fork [get_ports wp_proxy]
} else {
    set fork [get_pins _493_/Y]
}
set latch_data [get_pins -quiet wp_*/D]
if {[llength $latch_data]} {
    report_checks -through [get_pins wp_*/Q] -to [get_pins {_510_/D _511_/D}] \
        -path_delay min_max -digits 6 -group_path_count 4 -endpoint_path_count 2 \
        -format full_clock_expanded > transparent.rpt
    report_checks -to $latch_data -path_delay min_max -digits 6 \
        -group_path_count 8 -endpoint_path_count 4 -format full_clock_expanded > latch.rpt
} else {
    report_checks -through $fork -to [get_pins {_510_/D _511_/D}] \
        -path_delay min_max -fields {capacitance slew} -digits 6 \
        -group_path_count 4 -endpoint_path_count 2 > fork.rpt
}

set fp [open arrivals.tsv w]
foreach pin [get_pins -of_objects [get_cells *] -filter "direction == output"] {
    set row [list [get_property $pin full_name]]
    foreach sense {min max} {
        foreach edge {rise fall} {
            lappend row [get_property $pin arrival_${sense}_$edge]
        }
    }
    puts $fp [join $row "\t"]
}
close $fp

set fp [open paths.tsv w]
puts $fp "pin\tsense\tedge\tarrival_ps\tcapture_latency_ps\tmargin_ps\tslack_ps\tpath"
foreach pin [concat [get_pins _50*/D] [get_pins {_510_/D _511_/D}] $latch_data] {
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -from [all_clocks] -${edge}_to $pin -path_delay $sense]
            if {[llength $paths] != 1} {
                error "Expected one $sense $edge path to [get_property $pin full_name]"
            }
            set path [lindex $paths 0]
            set row [list [get_property $pin full_name] $sense $edge]
            foreach property {data_arrival_time target_clk_delay margin slack} {
                lappend row [expr {1e12 * [$path $property]}]
            }
            set names {}
            foreach point [get_property $path points] {
                lappend names [get_property [get_property $point pin] full_name]
            }
            lappend row [join $names " "]
            puts $fp [join $row "\t"]
        }
    }
}
close $fp
