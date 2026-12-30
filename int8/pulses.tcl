# OpenSTA reference edges are at 0 and 10 ns. The Python scheduler places
# each external pulse relative to the actual launch at the clk port.
read_liberty $env(LIB)
read_liberty proxy.lib
read_verilog $env(NETLIST)
link_design int8_array
read_spef $env(SPEF)
report_parasitic_annotation -report_unannotated > annotation.rpt
create_clock -period 10 [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_propagated_clock [get_clocks clk]
set_load 0.006 [all_outputs]
set controls [get_ports {fast* eval*}]
set_input_delay 0 -clock clk $controls
set_input_transition 0.024 $controls

proc profile {pin} {
    set row [list pin [get_property $pin full_name]]
    set vertex [lindex [$pin vertices] 0]
    set net [get_nets -of_objects $pin]
    lappend row [expr {1e15 * [$net capacitance [sta::cmd_corner] max]}]
    foreach edge {rise fall} {
        lappend row [expr {1e12 * [$vertex slew $edge max]}]
        foreach sense {min max} {
            lappend row [expr {1000 * [get_property $pin arrival_${sense}_$edge]}]
        }
    }
    puts [join $row]
}

set relays [get_cells -filter {ref_name == pulse_relay} *]
set pins [get_pins -of_objects $relays]
set captures {}
foreach pin $pins {
    set name [get_property $pin full_name]
    if {[string match "pe*_l1_*/X" $name]} {
        set d {}
        foreach sink [get_pins -of_objects [get_nets -of_objects $pin] -filter {direction == input}] {
            if {![string match "*/DIODE" [get_property $sink full_name]]} { lappend d $sink }
        }
        if {[llength $d] != 1 || ![string match "*/D" [get_property $d full_name]]} {
            error "Expected one product flip-flop at $name"
        }
        lappend captures $d
        puts "capture $name [get_property $d full_name]"
    }
}

# Only E rising can start evaluation. Only FAST falling can start reset.
# Keep the entire path from each port so both include the routed leaf delay.
set_disable_timing -from FAST -to X $relays
foreach mode {E FAST} {
    if {$mode eq "FAST"} {
        unset_disable_timing -from FAST -to X $relays
        set_disable_timing -from E -to X $relays
    }
    report_checks -unconstrained -path_delay min_max > /dev/null
    puts "mode $mode"
    foreach pin $pins {
        profile $pin
        set name [get_property $pin full_name]
        if {![string match "*/X" $name]} {
            set sources {}
            foreach source [get_fanin -to $pin -startpoints_only] {
                lappend sources [get_property $source full_name]
            }
            puts "sources $name [join $sources]"
        }
    }
    foreach d $captures { profile $d }
    if {$mode eq "E"} {
        foreach pin [all_registers -clock_pins] { profile $pin }
        foreach pin [all_registers -output_pins] { profile $pin }
        report_pulse_width_checks -digits 7 -no_line_splits > clock.rpt
    }
    # The reference setup and hold paths supply the Liberty checks at
    # the actual data/clock slews and the propagated target clock latency.
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -from $controls -${edge}_to $captures \
                -path_delay $sense -endpoint_path_count 1 -group_path_count [llength $captures]]
            foreach path $paths {
                set row [list constraint [get_property [get_property $path endpoint] full_name] \
                    $sense $edge [get_property [get_property $path startpoint] full_name]]
                foreach property {data_arrival_time target_clk_delay margin slack} {
                    lappend row [expr {1e12 * [$path $property]}]
                }
                puts [join $row]
            }
        }
    }
}
