# Measure the input window and output arrival at a specified external load.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design delay_sensor_wave
set_cmd_units -time ns -capacitance pF
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
set_propagated_clock [all_clocks]
set_input_transition 0.1 [get_ports {clk probe}]
set_input_delay -clock clk 0 [get_ports probe]
set_output_delay -clock clk 0 [get_ports taps*]
set_load 0.003 [get_ports taps*]
report_checks -path_delay min_max -group_path_count 6 -format full_clock_expanded -digits 6 > io.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > io_limits.rpt
set fp [open io.tsv w]
puts $fp "pin\tsense\tedge\tslack_ps"
foreach sense {min max} {
    foreach edge {rise fall} {
        foreach target [list [get_pins launch/D] [get_ports taps*]] {
            set paths [find_timing_paths -${edge}_to $target -path_delay $sense -group_path_count 2]
            foreach path $paths {
                set pin [get_property [get_property $path endpoint] full_name]
                puts $fp [join [list $pin $sense $edge [expr {1e12 * [$path slack]}]] "\t"]
            }
        }
    }
}
close $fp
