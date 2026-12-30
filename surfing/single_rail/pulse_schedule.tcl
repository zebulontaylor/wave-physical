read_liberty $::env(SR_LIB)
read_liberty $::env(SR_PROXY)
read_verilog mapped.v
link_design dot4_sr
if {$::env(SR_SPEF) ne ""} {
    read_spef $::env(SR_SPEF)
    report_parasitic_annotation -report_unannotated
}

# Launch all roots at zero. The source waveform timing is solved separately.
create_clock -name origin -period 10
set_input_delay 0 -clock origin [all_inputs]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.024 [get_ports $::env(SR_ROOTS)]
set_load 0.006 [all_outputs]
set relays [get_cells $::env(SR_RELAYS)]
set pins [get_pins -of_objects $relays]

# The proxy carries leaf delays and output slew. Run the two launch arcs
# separately so the reset cannot mask the first or last evaluation path.
set_disable_timing -from FAST -to X $relays
foreach mode {E FAST} {
    if {$mode eq "FAST"} {
        unset_disable_timing -from FAST -to X $relays
        set_disable_timing -from E -to X $relays
    }
    report_checks -unconstrained -path_delay min_max > /dev/null
    puts "mode $mode"
    foreach pin $pins {
        set row [list arrival [get_property $pin full_name]]
        foreach edge {rise fall} {
            foreach sense {min max} {
                lappend row [get_property $pin arrival_${sense}_$edge]
            }
        }
        puts $row
        report_slews $pin
        if {[info exists ::env(SR_PROFILE)] && $::env(SR_PROFILE) && $mode eq "E"} {
            # OpenSTA reports wire plus pin loads in F and slews in seconds.
            set net [get_nets -of_objects $pin]
            set vertex [lindex [$pin vertices] 0]
            set load [expr {1e15 * [$net capacitance [sta::cmd_corner] max]}]
            set rise [expr {1e12 * [$vertex slew rise max]}]
            set fall [expr {1e12 * [$vertex slew fall max]}]
            puts [list profile [get_property $pin full_name] $load $rise $fall]
        }
    }
}
