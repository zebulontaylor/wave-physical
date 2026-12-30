# OpenROAD physical flow for macro-based WS systolic arrays (4x4 or 8x8).
# Instantiates hard macro ws4_dot_macro (4 instances for 4x4, 16 instances for 8x8).
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_lef $::env(MACRO_LEF)
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty $::env(MACRO_LIB)
read_verilog mapped.v
link_design $::env(TOP_NAME)

set target_ns $::env(TARGET_NS)
create_clock -period $target_ns [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_input_transition 0.024 [get_ports {fast* eval*}]
set_load 0.006 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]
set_false_path -from [get_ports {fast* eval*}]

set die_w $::env(DIE_W)
set die_h $::env(DIE_H)
initialize_floorplan -site $site \
    -die_area [list 0 0 $die_w $die_h] \
    -core_area [list 10 10 [expr {$die_w - 10}] [expr {$die_h - 10}]]
source $pdk/sky130hd.tracks

# Place all ws4_dot_macro instances deterministically on a site-aligned grid.
source macros_place.tcl

# Keep a 2.76x2.72 um placement halo around macros so std cells do not choke pin edges.
set block [ord::get_db_block]
set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
foreach inst [$block getInsts] {
    if {[[$inst getMaster] isBlock]} {
        set b [$inst getBBox]
        set hx [expr {int(2.76 * $dbu)}]
        set hy [expr {int(2.72 * $dbu)}]
        odb::dbBlockage_create $block [expr {[$b xMin] - $hx}] [expr {[$b yMin] - $hy}] \
            [expr {[$b xMax] + $hx}] [expr {[$b yMax] + $hy}]
    }
}
tapcell {*}$tapcell_args

# Standard cell + macro PDN (connects top met5 stripes to macro met4 stripes).
source $pdk/sky130hd.pdn.tcl
pdngen

set_routing_layers -signal $global_routing_layers -clock $global_routing_clock_layers
foreach adjustment $global_routing_layer_adjustments {
    set_global_routing_layer_adjustment {*}$adjustment
}
source $pdk/sky130hd.rc
set_wire_rc -signal -layer $wire_rc_layer
set_wire_rc -clock -layer $wire_rc_layer_clk
set_dont_use $dont_use

set placement {-density 0.55 -pad_left 1 -pad_right 1}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
estimate_parasitics -placement

repair_design -slew_margin 15 -cap_margin 15
detailed_placement
estimate_parasitics -placement

# Build lean balanced clock tree to shell FFs and macro clk pins (no dummy loads).
set cts_bufs {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8 sky130_fd_sc_hd__clkbuf_16}
clock_tree_synthesis -buf_list $cts_bufs -root_buf sky130_fd_sc_hd__clkbuf_16 \
    -sink_clustering_enable -sink_clustering_size 30 -sink_clustering_max_diameter 150 \
    -dont_use_dummy_load
repair_clock_nets
detailed_placement
estimate_parasitics -placement
set_propagated_clock [all_clocks]

repair_timing -setup -hold -setup_margin 0.05 -hold_margin 0.05
detailed_placement
check_placement -verbose

pin_access
global_route -guide_file route.guide -congestion_iterations 100
for {set pass 0} {$pass <= 8} {incr pass} {
    detailed_route -no_pin_access -output_drc drc.rpt -verbose 0
    set antennas [check_antennas -report_file antenna.rpt]
    if {!$antennas || $pass == 8} {break}
    repair_antennas -iterations 5
}
set drc [detailed_route_num_drvs]
puts "ROUTE routed=[design_is_routed] drc=$drc antenna=$antennas"
if {![design_is_routed] || $drc || $antennas} {error "Array route failed"}

write_verilog -sort -remove_cells sky130_fd_sc_hd__tapvpwrvgnd_1 routed.v
set block [ord::get_db_block]
set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
set cells [open cells.tsv w]
foreach inst [$block getInsts] {
    set master [$inst getMaster]
    puts $cells [join [list [$inst getName] [$master getName] \
        [expr {[$master getWidth] * [$master getHeight] / double($dbu * $dbu)}]] "\t"]
}
close $cells
set core [$block getCoreArea]
set die [$block getDieArea]
puts "Core area [expr {[$core dx] * [$core dy] / double($dbu * $dbu)}]"
puts "Die area [expr {[$die dx] * [$die dy] / double($dbu * $dbu)}]"
report_design_area

filler_placement $filler_cells
global_connect
check_placement -verbose
foreach rail {VDD VSS} {
    check_power_grid -net $rail -dont_require_terminals -error_file ${rail}.rpt
}
write_db routed.odb
write_def routed.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $pdk/sky130hd.rcx_rules
write_spef routed.spef
