# Top-level physical route for 8-macro shared cluster: [dot0..3][gen][dot4..7].
# Central ws4_m2_gen drives 4 macros left and 4 macros right (max reach ~340 um).
set pdk $::env(SKY130HD)
set gen_dir $::env(GEN_DIR)
set dot_dir $::env(DOT_DIR)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_lef $gen_dir/ws4_m2_gen.lef
read_lef $dot_dir/ws4_m2_dot.lef
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty $gen_dir/ws4_m2_gen.lib
read_liberty $dot_dir/ws4_m2_dot.lib
read_verilog mapped.v
link_design ws4_m2_cluster8

create_clock -period 1.8 [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.080 [get_ports clk]
set_load 0.012 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]

# 8x 78.20 + 1x 18.40 + 8x 4.60 gaps + margins = 699.20 x 136.00 um die.
set die_w 699.20
set die_h 136.00
initialize_floorplan -site $site \
    -die_area [list 0 0 $die_w $die_h] \
    -core_area [list 5.52 5.44 [expr {$die_w - 5.52}] [expr {$die_h - 5.44}]]
source $pdk/sky130hd.tracks

# Place symmetric 8-macro row: [dot0][dot1][dot2][dot3][gen][dot4][dot5][dot6][dot7] with 4.60 um gaps.
set y0 21.76
place_macro -macro_name u_dot_0 -location [list 8.28   $y0] -orientation R0
place_macro -macro_name u_dot_1 -location [list 91.08  $y0] -orientation R0
place_macro -macro_name u_dot_2 -location [list 173.88 $y0] -orientation R0
place_macro -macro_name u_dot_3 -location [list 256.68 $y0] -orientation R0
place_macro -macro_name u_gen   -location [list 339.48 $y0] -orientation R0
place_macro -macro_name u_dot_4 -location [list 362.48 $y0] -orientation R0
place_macro -macro_name u_dot_5 -location [list 445.28 $y0] -orientation R0
place_macro -macro_name u_dot_6 -location [list 528.08 $y0] -orientation R0
place_macro -macro_name u_dot_7 -location [list 610.88 $y0] -orientation R0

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

add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {^VDD$} -power
add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {VPWR}
add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {VPB}
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {^VSS$} -ground
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {VGND}
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {VNB}
global_connect
source $pdk/sky130hd.pdn.tcl
pdngen

set_routing_layers -signal met1-met5 -clock met2-met5
foreach adjustment {{met1 0.5} {met2 0.5} {met3 0.5} {met4 0.5} {met5 0.5}} {
    set_global_routing_layer_adjustment {*}$adjustment
}
source $pdk/sky130hd.rc
set_wire_rc -signal -layer met3
set_wire_rc -clock -layer met4
set_dont_use $dont_use

set_io_pin_constraint -region top:335.0-363.0 -pin_names {clk rst}
set_io_pin_constraint -region top:* -pin_names {w_load a[*] w_in[*]}
set_io_pin_constraint -region bottom:* -pin_names {w_out[*] dot_q[*]}

place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer

clock_tree_synthesis -root_buf sky130_fd_sc_hd__clkbuf_4 \
    -buf_list {sky130_fd_sc_hd__clkbuf_4} \
    -sink_clustering_enable -dont_use_dummy_load
detailed_placement
check_placement -verbose

pin_access
global_route -guide_file route.guide -congestion_iterations 100
for {set pass 0} {$pass <= 4} {incr pass} {
    detailed_route -no_pin_access -output_drc drc.rpt -verbose 0
    set antennas [check_antennas -report_file antenna.rpt]
    if {!$antennas || $pass == 4} {break}
    repair_antennas
}
set drc [detailed_route_num_drvs]
puts "ROUTE routed=[design_is_routed] drc=$drc antenna=$antennas"
if {![design_is_routed] || $drc || $antennas} {error "ws4_m2_cluster8 route failed"}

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
