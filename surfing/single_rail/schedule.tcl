read_liberty $::env(SR_LIB)
read_verilog mapped.v
link_design dot4_sr
if {$::env(SR_SPEF) ne ""} {
    read_spef $::env(SR_SPEF)
    report_parasitic_annotation -report_unannotated
}

# Match linear source ramps at the SKY130 Liberty 20% and 80% thresholds.
create_clock -name data -period 10
set_input_delay 0 -clock data [get_ports $::env(SR_DATA)]
set_input_transition 0.018 [get_ports $::env(SR_DATA)]
set_load 0.006 [all_outputs]
foreach phase $::env(SR_PHASES) {
    create_clock -name $phase -period 10 [get_ports $phase]
    set_input_transition 0.024 [get_ports $phase]
    set_propagated_clock [get_clocks $phase]
}

# Each launch starts with stable D. Only the opening GATE edge launches Q.
set banks [get_cells $::env(SR_LATCHES)]
set_disable_timing -from D -to Q $banks
set pins [get_pins -of_objects $banks -filter "name == D"]
set gates [get_pins -of_objects $banks -filter "name == GATE"]
set outputs [get_pins -of_objects $banks -filter "name == Q"]
report_pulse_width_checks -digits 6 $gates
foreach pin [concat $pins $gates $outputs] {
    set row [list arrival [get_property $pin full_name]]
    foreach edge {rise fall} {
        foreach sense {min max} {
            lappend row [get_property $pin arrival_${sense}_$edge]
        }
    }
    puts $row
    report_slews $pin
}

# The reference clock only retrieves constraints. Its period and borrowed
# time do not enter the phase search.
foreach sense {min max} {
    foreach edge {rise fall} {
        set paths [find_timing_paths -${edge}_to $pins -path_delay $sense \
            -group_path_count [llength $pins] -endpoint_path_count 1]
        foreach path $paths {
            set pin [get_property [get_property $path endpoint] full_name]
            puts "constraint $pin $sense $edge [expr {1e12 * [$path margin]}]"
        }
    }
}
