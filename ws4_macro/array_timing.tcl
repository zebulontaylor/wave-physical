# Top-level OpenSTA timing, clock skew, and inter-macro pulse arrival check.
read_liberty $env(LIB)
read_liberty $env(MACRO_LIB)
read_verilog routed.v
link_design $env(TOP_NAME)
read_spef routed.spef
report_parasitic_annotation -report_unannotated > annotation.rpt

create_clock -name clk -period 10 [get_ports clk]
set_clock_uncertainty 0.020 [get_clocks clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_input_transition 0.024 [get_ports {fast* eval*}]
set_propagated_clock [get_clocks clk]
set_load 0.006 [all_outputs]

set data [get_ports {a[*] w_in[*] w_load rst in_valid in_first in_last}]
set_input_delay -clock clk -clock_fall 0 $data
set_input_delay 0 -clock clk [get_ports {fast* eval*}]

# Report exact top-level clk and fast/eval arrivals at every ws4_dot_macro instance pin
# BEFORE masking fast/eval with set_false_path for ordinary shell timing.
report_checks -unconstrained -path_delay min_max > /dev/null
set mp [open macro_pins.tsv w]
foreach cell [get_cells m_*] {
    set cname [get_property $cell full_name]
    foreach pname {clk fast0 eval0 fast1 eval1} {
        set pin [get_pins "${cname}/${pname}"]
        set vertex [lindex [$pin vertices] 0]
        set net [get_nets -of_objects $pin]
        set cap [expr {1e15 * [$net capacitance [sta::cmd_corner] max]}]
        set r0 [expr {1000 * [get_property $pin arrival_min_rise]}]
        set r1 [expr {1000 * [get_property $pin arrival_max_rise]}]
        set f0 [expr {1000 * [get_property $pin arrival_min_fall]}]
        set f1 [expr {1000 * [get_property $pin arrival_max_fall]}]
        set rs [expr {1e12 * [$vertex slew rise max]}]
        set fs [expr {1e12 * [$vertex slew fall max]}]
        puts $mp [join [list $cname $pname $cap $r0 $r1 $f0 $f1 $rs $fs] "\t"]
    }
}
close $mp

set_false_path -from [get_ports {fast* eval*}]

report_checks -from [all_registers -clock_pins] -path_delay min_max \
    -format full_clock_expanded -digits 6 > critical.rpt
report_check_types -max_slew -max_capacitance -max_fanout -violators > limits.rpt
report_pulse_width_checks -digits 7 -no_line_splits > clock_width.rpt
report_check_types -min_period -digits 7 -no_line_splits > min_period.rpt
report_clock_skew -digits 6 > skew.rpt

# Report all FF/macro setup and hold endpoints (excluding fast/eval false paths).
set paths_file [open paths.tsv w]
foreach group {ff input} {
    set sources [expr {$group eq "ff" ? [all_registers -clock_pins] : $data}]
    foreach sense {min max} {
        foreach edge {rise fall} {
            set paths [find_timing_paths -from $sources -${edge}_to [all_registers -data_pins] \
                -path_delay $sense -endpoint_path_count 1 -group_path_count 5000]
            foreach path $paths {
                set ep [get_property [get_property $path endpoint] full_name]
                if {[string match "m_*/fast*" $ep] || [string match "m_*/eval*" $ep]} {continue}
                set row [list $group $sense $edge [get_property [get_property $path startpoint] full_name] \
                    $ep [expr {1e12 * [$path slack]}]]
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
