# Record propagation and the unloaded gate model before applying the I/O budget.
source [file join [file dirname [info script]] .. .. gate export.tcl]

set_cmd_units -time ns -capacitance pF
set_input_transition 0.1 [get_ports probe]
set_input_delay -clock clk 0 [get_ports probe]
set_output_delay -clock clk 0 [get_ports taps*]
set_load 0.003 [get_ports taps*]
report_check_types -max_slew -max_capacitance -max_fanout -violators > io_limits.rpt
set fp [open io.tsv w]
puts $fp "pin\tsense\tedge\tslack_ps"
foreach sense {min max} {
    foreach edge {rise fall} {
        foreach target [list [get_pins launch/D] [get_ports taps*]] {
            set paths [find_timing_paths -${edge}_to $target -path_delay $sense \
                       -endpoint_path_count 1 -group_path_count 4]
            foreach path $paths {
                set pin [get_property [get_property $path endpoint] full_name]
                puts $fp [join [list $pin $sense $edge [expr {1e12 * [$path slack]}]] "\t"]
            }
        }
    }
}
close $fp
