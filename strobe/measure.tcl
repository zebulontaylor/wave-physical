read_liberty $env(LIB)
read_verilog routed.v
link_design wave_strobe
set_cmd_units -time ns -capacitance pF
read_spef routed.spef
report_parasitic_annotation -report_unannotated > parasitics.rpt
create_clock -period 10 [get_ports clk]
set_propagated_clock [all_clocks]
set_input_transition 0.1 [all_inputs]
set_load 0.010 [all_outputs]
set_output_delay -clock clk 0 [all_outputs]
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
write_sdf -no_timestamp -include_typ -digits 6 $env(TAG).sdf

set fp [open $env(TAG).tsv w]
puts $fp "code port rise_ps fall_ps rise_slew_ps fall_slew_ps"
for {set code 0} {$code < 8} {incr code} {
    for {set i 0} {$i < 3} {incr i} {
        set_case_analysis [expr {($code >> $i) & 1}] [get_ports [format {code[%d]} $i]]
    }
    report_checks -to [all_outputs] -path_delay max -group_path_count 4 -fields {slew cap} -digits 6 > $env(TAG)_${code}.rpt
    foreach port [all_outputs] {
        set name [get_property $port full_name]
        set row [list $code $name]
        foreach edge {rise fall} {
            set paths [find_timing_paths -from [get_ports clk] -${edge}_to $port -path_delay max]
            if {[llength $paths] != 1} {error "invalid $name $edge path"}
            lappend row [expr {1e12 * [[lindex $paths 0] data_arrival_time]}]
        }
        foreach edge {rise fall} {
            set slew($code,$name,$edge) [get_property $port slew_max_$edge]
            lappend row [expr {1000 * $slew($code,$name,$edge)}]
        }
        puts $fp $row
    }
}
close $fp

# Use the output transitions at a directly connected reference flop.
# This second design adds no capacitance to the extracted path.
read_verilog $env(SINK)
link_design sink
create_clock -period 10 [get_ports clk]
set_propagated_clock [all_clocks]
for {set code 0} {$code < 8} {incr code} {
    foreach name {launch_clk capture_clk} {
        foreach edge {rise fall} {
            set_input_transition -$edge $slew($code,$name,$edge) [get_ports clk]
        }
        report_pulse_width_checks -digits 7 -no_line_splits > $env(TAG)_${code}_${name}.rpt
    }
}
