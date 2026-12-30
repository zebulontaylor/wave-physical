read_liberty $env(LIB)
read_liberty relay.lib
read_verilog routed.v
link_design int8_array
read_spef routed.spef
report_parasitic_annotation -report_unannotated > annotation.rpt
create_clock -name clk -period 10 [get_ports clk]
set_clock_uncertainty 0.020 [get_clocks clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_propagated_clock [all_clocks]
set_load 0.006 [all_outputs]
# The board drives data and synchronous commands on the falling edge.
# Pulse roots are independently scheduled against the rising edge.
set data [get_ports {a[*] b[*] rst in_valid in_first in_last}]
if {[llength $data] != 36} {error "missing data/command ports"}
set_input_delay -clock clk -clock_fall 0 $data
if {[llength [get_ports -quiet fast*]]} {
    set_input_transition 0.024 [get_ports {fast* eval*}]
}
report_checks -from [all_registers -clock_pins] -path_delay min_max \
    -format full_clock_expanded -digits 6 > critical.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_pulse_width_checks -digits 7 -no_line_splits > clock_width.rpt
report_check_types -min_period -digits 7 -no_line_splits > min_period.rpt
report_clock_skew -digits 6 > skew.rpt

# Keep primary input paths separate because they have half a clock period.
set pins [all_registers -data_pins]
set paths_file [open paths.tsv w]
foreach group {ff input} {
    set sources [expr {$group eq "ff" ? [all_registers -clock_pins] : $data}]
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -from $sources -${edge}_to $pins \
                -path_delay $sense -endpoint_path_count 1 -group_path_count [llength $pins]]
            foreach path $paths {
                set row [list $group $sense $edge [get_property [get_property $path startpoint] full_name] \
                    [get_property [get_property $path endpoint] full_name] [expr {1e12 * [$path slack]}]]
                puts $paths_file [join $row "\t"]
            }
        }
    }
}
close $paths_file
set caps [open clock_caps.tsv w]
foreach net [get_nets *] {
    if {[string match "clknet*" [get_property $net full_name]]} {
        puts $caps "[get_property $net full_name]\t[expr {1e15 * [$net capacitance [sta::cmd_corner] max]}]"
    }
}
close $caps

set fp [open pulse_receivers.txt w]
foreach cell [get_cells -quiet pe*_l1_*] {
    set net [get_nets -of_objects [get_pins "[get_property $cell full_name]/X"]]
    set pin {}
    foreach sink [get_pins -of_objects $net -filter {direction == input}] {
        if {[string match "*/D" [get_property $sink full_name]]} {lappend pin $sink}
    }
    if {[llength $pin] != 1} {error "Expected a single product capture register"}
    puts $fp [get_property $pin full_name]
}
close $fp
