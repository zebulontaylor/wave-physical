# Hard macro OpenROAD flow for shared ws4_m2_gen (matches 95.20 um height of ws4_m2_dot).
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog mapped.v
link_design ws4_m2_gen

create_clock -period 1.8 [get_ports clk]
set_input_transition 0.018 [get_ports rst]
set_input_transition 0.080 [get_ports clk]
set_load 0.040 [get_ports {wave0 wave1 wtog rtog}]
set_clock_uncertainty 0.020 [all_clocks]

# Compact vertical strip matching ws4_m2_dot height (95.20 um): 40 * 0.46 = 18.40 um wide!
# Core: 12.88 x 89.76 = 1,156.1 um^2 (~42% cell util for ~480 um^2).
set die_w 18.40
set die_h 95.20
initialize_floorplan -site $site \
    -die_area [list 0 0 $die_w $die_h] \
    -core_area [list 2.76 2.72 [expr {$die_w - 2.76}] [expr {$die_h - 2.72}]]
source $pdk/sky130hd.tracks
tapcell {*}$tapcell_args

add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {^VDD$} -power
add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {VPWR}
add_global_connection -defer_connection -net {VDD} -inst_pattern {.*} -pin_pattern {VPB}
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {^VSS$} -ground
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {VGND}
add_global_connection -defer_connection -net {VSS} -inst_pattern {.*} -pin_pattern {VNB}
global_connect
set_voltage_domain -name {CORE} -power {VDD} -ground {VSS}
define_pdn_grid -name {macro_grid} -voltage_domains {CORE}
add_pdn_stripe -grid {macro_grid} -layer {met1} -width {0.48} -pitch {5.44} -offset {0} -followpins
add_pdn_stripe -grid {macro_grid} -layer {met4} -width {1.600} -pitch {9.200} -offset {4.600} -extend_to_boundary
add_pdn_connect -grid {macro_grid} -layers {met1 met4}
pdngen

set_routing_layers -signal met1-met4 -clock met1-met4
foreach adjustment {{met1 0.5} {met2 0.5} {met3 0.5} {met4 0.5}} {
    set_global_routing_layer_adjustment {*}$adjustment
}
source $pdk/sky130hd.rc
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
set_dont_use $dont_use

set_io_pin_constraint -region top:* -pin_names {clk rst wave0 wave1 wtog rtog}

set placement {-density 0.52 -pad_left 1 -pad_right 1}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
estimate_parasitics -placement

set_dont_touch [get_cells *]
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
if {![design_is_routed] || $drc || $antennas} {error "ws4_m2_gen route failed"}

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

write_abstract_lef ws4_m2_gen.lef
write_timing_model -library_name ws4_m2_gen_lib -cell_name ws4_m2_gen ws4_m2_gen.lib
