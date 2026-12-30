set pdk $env(SKY130HD)
source $pdk/sky130hd.vars
proc platform_file {path} {
    return [file join $::pdk [file tail $path]]
}
sta::set_thread_count 1
read_lef [platform_file $tech_lef]
read_lef [platform_file $std_cell_lef]
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog mapped.v
link_design wave_strobe
create_clock -period 10 [get_ports clk]
set_input_transition 0.1 [all_inputs]
set_load 0.010 [all_outputs]

# The delay chain and both output drivers are the clock network.
initialize_floorplan -site $site -die_area {0 0 60 60} -core_area {10 10 50 50}
source [platform_file $tracks_file]
tapcell {*}$tapcell_args
source [platform_file $pdn_cfg]
pdngen
set_routing_layers -signal $global_routing_layers -clock $global_routing_clock_layers
foreach adjustment $global_routing_layer_adjustments {
    set_global_routing_layer_adjustment {*}$adjustment
}
source [platform_file $layer_rc_file]
set_wire_rc -signal -layer $wire_rc_layer
set_wire_rc -clock -layer $wire_rc_layer_clk
global_placement -density 0.4 -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement -density 0.4
detailed_placement
check_placement -verbose
pin_access
global_route -guide_file route.guide -congestion_iterations 100
detailed_route -no_pin_access -output_drc drc.rpt -verbose 0
set drc [detailed_route_num_drvs]
set antennas [check_antennas -report_file antenna.rpt]
puts "ROUTE routed=[design_is_routed] drc=$drc antenna=$antennas"
if {![design_is_routed] || $drc || $antennas} {
    error "Inspect drc.rpt and antenna.rpt"
}
report_design_area
write_verilog -sort -remove_cells sky130_fd_sc_hd__tapvpwrvgnd_1 routed.v
filler_placement $filler_cells
global_connect
check_placement -verbose
write_db routed.odb
write_def routed.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file [platform_file $rcx_rules_file]
write_spef routed.spef
