# Match the other two gate exports' unloaded output model. The connected
# STA pass separately includes receiver pin loads and the five RC links.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns
create_clock -period 10 [get_ports ref_clk]
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_input_transition 0.1 [get_ports ref_clk]
set_propagated_clock [all_clocks]
set fp [open paths.tsv w]
set pins [all_registers -data_pins]
foreach sense {min max} {
    foreach edge {rise fall} {
        set paths [find_timing_paths -from [all_registers] -${edge}_to $pins \
            -path_delay $sense -endpoint_path_count 1 -group_path_count [llength $pins]]
        foreach path $paths {
            puts $fp "[get_property [get_property $path endpoint] full_name]\t$sense\t$edge\t[$path slack]"
        }
    }
}
close $fp
write_sdf -no_timestamp -include_typ -digits 6 raw.sdf
