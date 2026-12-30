# Run one corner in a fresh process. The reference period only establishes
# the setup/hold edge relationship. The exported bounds use actual arrivals.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns
set clock_port clk
if {[info exists ::env(WAVE_CLOCK_PORT)]} {
    set clock_port $::env(WAVE_CLOCK_PORT)
}
create_clock -period 10 [get_ports $clock_port]
if {$env(PARASITICS) ne ""} {
    read_spef $env(PARASITICS)
    report_parasitic_annotation -report_unannotated > parasitics.rpt
    set_input_transition 0.1 [get_ports $clock_port]
    set_propagated_clock [all_clocks]
} else {
    set_clock_transition 0.1 [all_clocks]
}
report_checks -path_delay min_max -format full_clock_expanded -digits 6 > critical.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
# SKY130 HD specifies pulse widths. A separate Liberty period constraint
# would also have to enter the solver, even if it passes at 10 ns.
report_check_types -min_period -digits 7 -no_line_splits > min_period.rpt
if {[file size min_period.rpt]} {
    error "Unmodeled Liberty minimum period constraint. See min_period.rpt"
}

set pins [all_registers -data_pins]
# Query pin arrivals before path enumeration. OpenSTA can
# invalidate existing path objects when it updates the timing graph.
foreach pin $pins {
    set name [get_property $pin full_name]
    foreach sense {min max} {
        foreach edge {rise fall} {
            set extremes($name,$sense,$edge) [get_property $pin arrival_${sense}_$edge]
        }
    }
}
set fp [open paths.tsv w]
puts $fp "pin\tsense\tedge\tlaunch\tarrival_ps\tcapture_latency_ps\tmargin_ps\tslack_ps"
foreach sense {min max} {
    foreach edge {rise fall} {
        # Split by transition so the worst slack on one edge cannot hide
        # a wider arrival range or a larger library constraint on the other.
        set paths [find_timing_paths -from [all_clocks] -${edge}_to $pins \
            -path_delay $sense -endpoint_path_count 1 -group_path_count [llength $pins]]
        foreach path $paths {
            set pin [get_property $path endpoint]
            set name [get_property $pin full_name]
            set extreme $extremes($name,$sense,$edge)
            if {abs(1e9 * [$path data_arrival_time] - $extreme) > 0.00001} {
                error "Slack-selected arrival differs from pin arrival at [get_property $pin full_name]"
            }
            set row [list $name \
                $sense $edge [get_property [get_property $path startpoint] full_name]]
            foreach property {data_arrival_time target_clk_delay margin slack} {
                lappend row [expr {1e12 * [$path $property]}]
            }
            puts $fp [join $row "\t"]
        }
    }
}
close $fp

if {$env(PARASITICS) ne ""} {
    set fp [open clock.tsv w]
    puts $fp "pin\trise_min_ns\trise_max_ns"
    foreach pin [all_registers -clock_pins] {
        puts $fp [join [list [get_property $pin full_name] \
            [get_property $pin arrival_min_rise] [get_property $pin arrival_max_rise]] "\t"]
    }
    close $fp
}

if {$env(INTERNAL)} {
    set fp [open internal.tsv w]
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
}
