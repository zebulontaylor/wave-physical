# Place the oscillator and both latches directly, without logic optimization or CTS.
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
proc platform_file {path} {return [file join $::pdk [file tail $path]]}
sta::set_thread_count 1
read_lef [platform_file $tech_lef]
read_lef [platform_file $std_cell_lef]
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog ring.v
link_design replica_ring
# The ring and NAND latches contain feedback. Only the extracted nets are used
# for timing. Their clocks are measured in a separate transistor simulation.
set_disable_timing [get_cells {u_start u_en u_pass}]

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

set placement {-density 0.36 -pad_left 1 -pad_right 1}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
check_placement -verbose
pin_access
global_route -guide_file route.guide -congestion_iterations 100
detailed_route -no_pin_access -output_drc drc.rpt -verbose 0
set antennas [check_antennas -report_file antenna.rpt]
set drc [detailed_route_num_drvs]
puts "ROUTE routed=[design_is_routed] drc=$drc antenna=$antennas"
if {![design_is_routed] || $drc || $antennas} {error "Check routing and antenna reports"}
report_design_area
write_verilog -sort -remove_cells sky130_fd_sc_hd__tapvpwrvgnd_1 routed.v
filler_placement $filler_cells
global_connect
check_placement -verbose
write_def routed.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file [platform_file $rcx_rules_file]
write_spef routed.spef
