# Prepare the same relay proxy as the pulse scheduler. D is an endpoint,
# and each run launches the next cone from only one of the two pulse inputs.
proc wave_route_profile {} {
    read_liberty $::env(SR_LIB)
    read_liberty $::env(SR_PROXY)
    read_verilog mapped.v
    link_design dot4_sr
    if {$::env(SR_SPEF) ne ""} {
        read_spef $::env(SR_SPEF)
        report_parasitic_annotation -report_unannotated
    }
    create_clock -name origin -period 10
    set_input_delay 0 -clock origin [all_inputs]
    set_input_transition 0.018 [all_inputs]
    set_input_transition 0.024 [get_ports $::env(SR_ROOTS)]
    set_load 0.006 [all_outputs]
    set relays [get_cells $::env(SR_RELAYS)]
    set data [get_pins -of_objects $relays -filter "name == D"]
    set_disable_timing -from FAST -to X $relays
    foreach mode {E FAST} {
        if {$mode eq "FAST"} {
            unset_disable_timing -from FAST -to X $relays
            set_disable_timing -from E -to X $relays
        }
        puts "mode $mode"
        foreach sense {min max} {
            report_checks -unconstrained -path_delay $sense -to $data \
                -group_path_count [llength $data] -endpoint_path_count 1 \
                -format json -fields net > $::env(SR_PATHS)/$mode.$sense.json
        }
        foreach pin [get_pins -of_objects $relays] {
            set row [list arrival [get_property $pin full_name]]
            foreach edge {rise fall} {
                foreach sense {min max} {
                    lappend row [get_property $pin arrival_${sense}_$edge]
                }
            }
            puts $row
            report_slews $pin
        }
    }
}

# Keep the default widths for pin access and OpenRCX. The larger spacings
# reserve two tracks on met1–met4 for the selected nets in global routing.
proc wave_route {} {
    set input [open wave_route.nets r]
    set nets [split [string trim [read $input]] "\n"]
    close $input
    set input [open wave_route.ndr r]
    set widths {}
    set spacings {}
    while {[gets $input line] >= 0} {
        lassign $line layer width spacing
        lappend widths $layer $width
        lappend spacings $layer $spacing
    }
    close $input
    create_ndr -name wave_spacing -width $widths -spacing $spacings
    foreach net $nets {
        assign_ndr -ndr wave_spacing -net $net
    }
    puts "WAVE_ROUTE wave_spacing [llength $nets] nets"
    set_debug_level GRT ndrInfo 1
    global_route -guide_file route.guide -congestion_iterations 100
}
