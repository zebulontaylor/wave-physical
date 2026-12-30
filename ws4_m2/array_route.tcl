# OpenROAD physical flow for full 4x4 (ws4_m2_array4) and 8x8 (ws4_m2_array8) WS systolic arrays
# with internal pulse generation in the generator and dot macros.
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_lef $::env(GEN_LEF)
read_lef $::env(DOT_LEF)
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty $::env(GEN_LIB)
read_liberty $::env(DOT_LIB)
read_verilog mapped.v
link_design $::env(TOP_NAME)

set target_ns $::env(TARGET_NS)
create_clock -period $target_ns [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
set_load 0.006 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]

set die_w $::env(DIE_W)
set die_h $::env(DIE_H)
initialize_floorplan -site $site \
    -die_area [list 0 0 $die_w $die_h] \
    -core_area [list 10 10 [expr {$die_w - 10}] [expr {$die_h - 10}]]
source $pdk/sky130hd.tracks

source macros_place.tcl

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
cut_rows -halo_width_x 2.76 -halo_width_y 2.72
tapcell {*}$tapcell_args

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

set cts_bufs {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8 sky130_fd_sc_hd__clkbuf_16}
clock_tree_synthesis -buf_list $cts_bufs -root_buf sky130_fd_sc_hd__clkbuf_16 \
    -sink_clustering_enable -sink_clustering_size 30 -sink_clustering_max_diameter 150 \
    -dont_use_dummy_load
# Move the shell capture edge earlier to meet read-selector hold. Apply
# this only to the seven-buffer register branch of the pulse experiment.
if {[info exists ::env(M2_TRIM_SHELL)] && $::env(M2_TRIM_SHELL)} {
    if {[llength [get_cells delaybuf_*_clk]] != 7 ||
        [get_full_name [get_nets -of_objects [get_pins clkbuf_regs_0_clk/A]]] ne "delaynet_6_clk"} {
        error "Unexpected CTS register branch"
    }
    foreach i {6 5 4 3} {remove_buffers delaybuf_${i}_clk}
    if {[llength [get_cells delaybuf_*_clk]] != 3} {error "Failed to trim shell clock"}
}
repair_clock_nets
detailed_placement
estimate_parasitics -placement
set_propagated_clock [all_clocks]

if {[info exists ::env(M2_FAST)] && $::env(M2_FAST)} {
    # The abstract latch model hides the read selector delay. Check the
    # extracted mux-to-register setup and hold paths in audit.py.
    set_dont_touch [get_nets -of_objects [get_pins {m_r0_c*/dot_q*}]]
}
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
if {![design_is_routed] || $drc || $antennas} {error "ws4_m2 array route failed"}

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
