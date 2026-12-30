# Hard macro OpenROAD flow for ws4_dot_macro (4-row x 1-col WS surfing dot).
# Signals route on met1-met3; internal PDN uses met1 followpins + met4 stripes;
# met5 is left open so top-level PDN connects directly via CORE_macro_grid_1.
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_lef $::env(RELAY_LEF)
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty relay.lib
read_verilog mapped.v
link_design ws4_dot_macro

create_clock -period 1.3 [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.080 [get_ports clk]
set_input_transition 0.024 [get_ports {fast0 eval0 fast1 eval1}]
set_load 0.012 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]

# Site-aligned die: 170 * 0.46 = 78.20 um wide, 35 * 2.72 = 95.20 um tall.
# Core: 72.68 x 89.76 um (6,523.8 um^2, ~52% cell util).
set die_w 78.20
set die_h 95.20
initialize_floorplan -site $site \
    -die_area [list 0 0 $die_w $die_h] \
    -core_area [list 2.76 2.72 [expr {$die_w - 2.76}] [expr {$die_h - 2.72}]]
source $pdk/sky130hd.tracks
tapcell {*}$tapcell_args

# Internal macro PDN: met1 followpins connected to met4 vertical stripes (no met5).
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
add_pdn_stripe -grid {macro_grid} -layer {met4} -width {1.600} -pitch {27.140} -offset {13.570} -extend_to_boundary
add_pdn_connect -grid {macro_grid} -layers {met1 met4}
pdngen

# Restrict all macro routing (signal + local clock) to met1-met4 so met5 stays
# completely open for top-level PDN (CORE_macro_grid_1) and over-macro routing.
set_routing_layers -signal met1-met4 -clock met1-met4
foreach adjustment {{met1 0.5} {met2 0.5} {met3 0.5} {met4 0.5}} {
    set_global_routing_layer_adjustment {*}$adjustment
}
source $pdk/sky130hd.rc
set_wire_rc -signal -layer met2
set_wire_rc -clock -layer met3
set_dont_use $dont_use

# Clean top-to-bottom pin plan for side-by-side and vertical array abutment:
# TOP: w_in, a, w_load, clk, fast/eval (all inputs on met2 vertical pins)
# BOTTOM: w_out, dot_q (all outputs on met2 vertical pins)
set_io_pin_constraint -region top:* -pin_names {w_in[0] w_in[1] w_in[2] w_in[3] a[0] a[1] a[2] a[3] a[4] a[5] a[6] a[7] a[8] a[9] a[10] a[11] a[12] a[13] a[14] a[15] w_load clk fast0 eval0 fast1 eval1}
set_io_pin_constraint -region bottom:* -pin_names {w_out[0] w_out[1] w_out[2] w_out[3] dot_q[0] dot_q[1] dot_q[2] dot_q[3] dot_q[4] dot_q[5] dot_q[6] dot_q[7] dot_q[8] dot_q[9]}

set placement {-density 0.56 -pad_left 1 -pad_right 1}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
estimate_parasitics -placement

# Preserve all proved P30 cells, boundary FFs, and single lean clk_root buffer.
set_dont_touch [get_cells p30_*]
set_dont_touch [get_cells {aq_* wq_* dq_* clk_root}]
repair_design -slew_margin 15 -cap_margin 15
detailed_placement
estimate_parasitics -placement
set_propagated_clock [all_clocks]

# Do not touch P30 or boundary FFs during timing repair (only weight shift paths).
repair_timing -setup -hold -setup_margin 0.05 -hold_margin 0.05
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
if {![design_is_routed] || $drc || $antennas} {error "Macro route failed"}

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

# Export abstract LEF (for top-level floorplanning/routing) and Liberty timing model.
write_abstract_lef ws4_dot_macro.lef
write_timing_model -library_name ws4_dot_macro_lib -cell_name ws4_dot_macro ws4_dot_macro.lib
