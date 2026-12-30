# Show cell and wire delays separately on the worst setup and hold paths.
read_liberty $env(LIB)
read_verilog $env(NETLIST)
link_design $env(TOP)
set_cmd_units -time ns
create_clock -period 10 [get_ports clk]
read_spef $env(PARASITICS)
report_parasitic_annotation -report_unannotated > parasitics.rpt
set_input_transition 0.1 [get_ports clk]
set_propagated_clock [all_clocks]
report_checks -path_delay min_max -format full_clock_expanded -fields {input_pin} \
    -digits 8 > critical.rpt
