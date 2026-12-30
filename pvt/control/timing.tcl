read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design pvt_pair
set_cmd_units -time ns -capacitance pF
create_clock -period 10 [get_ports ref_clk]
read_spef $env(SPEF)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_propagated_clock [all_clocks]
set_input_transition 0.1 [all_inputs]
set_load 0.003 [all_outputs]
set_input_delay -clock ref_clk 0 [get_ports {rst recalibrate}]
set_output_delay -clock ref_clk 0 [all_outputs]
if {$env(PERCENT)} {
    set_timing_derate -early [expr {1.0 - $env(PERCENT) / 100.0}]
    set_timing_derate -late [expr {1.0 + $env(PERCENT) / 100.0}]
}
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_check_types -min_period -digits 7 -no_line_splits > period.rpt
report_pulse_width_checks -digits 7 -no_line_splits > pulse.rpt
set regs [all_registers -data_pins]
set paths {-path_delay min_max -fields {slew cap} -digits 6 -format full_clock_expanded}
report_checks -from [all_registers] -to [get_pins control/*/D] {*}$paths > critical.rpt
report_checks -to [get_pins sensor/launch/D] {*}$paths > probe.rpt
report_checks -from [get_pins sensor/sample*/Q] -group_path_count 4 {*}$paths > samples.rpt
set fp [open paths.tsv w]
puts $fp "group\tpin\tsense\tedge\tslack_ps"
proc record {group source target} {
    foreach sense {min max} {
        foreach edge {rise fall} {
            set checks [find_timing_paths -from $source -${edge}_to $target -path_delay $sense \
                -endpoint_path_count 1 -group_path_count [llength $target]]
            foreach path $checks {
                set pin [get_property [get_property $path endpoint] full_name]
                puts $::fp [join [list $group $pin $sense $edge [expr {1e12 * [$path slack]}]] "\t"]
            }
        }
    }
}
record reg [all_registers] $regs
record out [all_registers] [all_outputs]
foreach name {rst recalibrate} {record $name [get_ports $name] $regs}
close $fp
source [file join [file dirname [info script]] limits.tcl]
