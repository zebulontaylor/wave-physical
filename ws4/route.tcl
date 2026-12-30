# Matched OpenROAD flow for ws4_array.
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
sta::set_thread_count 1
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
read_lef $::env(RELAY_LEF)
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty relay.lib
read_verilog mapped.v
link_design ws4_array
set is_surf [expr {[llength [get_ports -quiet fast0*]] > 0}]
create_clock -period 1.6 [get_ports clk]
set_input_transition 0.018 [all_inputs]
set_input_transition 0.100 [get_ports clk]
if {$is_surf} {
    set_input_transition 0.024 [get_ports {fast* eval*}]
}
set_load 0.006 [all_outputs]
set_clock_uncertainty 0.020 [all_clocks]
initialize_floorplan -site $site -die_area {0 0 280 280} -core_area {10 10 270 270}
source $pdk/sky130hd.tracks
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
set flat [expr {[info exists ::env(WS4_FLAT)] && $::env(WS4_FLAT)}]
if {$flat} {
    set placement {-density 0.50 -pad_left 1 -pad_right 1}
} else {
    set placement {-density 0.55 -pad_left 1 -pad_right 1}
    # Constrain the four systolic columns into four identical side-by-side regions
    # (62x105 um each along the top), leaving y=10..160 for launch/CSA/drain shell.
    set block [ord::get_db_block]
    set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
    for {set c 0} {$c < 4} {incr c} {
        set r [odb::dbRegion_create $block "col${c}_reg"]
        set x0 [expr {int((12 + $c * 64) * $dbu)}]
        set x1 [expr {int((74 + $c * 64) * $dbu)}]
        set y0 [expr {int(160 * $dbu)}]
        set y1 [expr {int(265 * $dbu)}]
        odb::dbBox_create $r $x0 $y0 $x1 $y1
        set g [odb::dbGroup_create $r "col${c}_grp"]
        foreach inst [$block getInsts] {
            if {[string match "col${c}_*" [$inst getName]]} {
                $g addInst $inst
            }
        }
    }
}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
# Remove guide regions after global placement so detailed placement legalizes cleanly with tapcells.
if {!$flat} {
    for {set c 0} {$c < 4} {incr c} {
        odb::dbRegion_destroy [$block findRegion "col${c}_reg"]
    }
}
set_placement_padding -global -left 1 -right 1
detailed_placement
estimate_parasitics -placement
# Only the pre-mapped variants have fixed column regions.
set columns [get_cells -quiet col*]
if {[llength $columns]} {set_dont_touch $columns}
repair_design -slew_margin 15 -cap_margin 15
detailed_placement
estimate_parasitics -placement
set midpoints [get_cells -quiet col*_mid_*]
if {[llength $midpoints]} {
    unset_dont_touch $midpoints
}
set cts_bufs {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8 sky130_fd_sc_hd__clkbuf_16}
clock_tree_synthesis -buf_list $cts_bufs -root_buf sky130_fd_sc_hd__clkbuf_16 \
    -sink_clustering_enable -sink_clustering_max_diameter $cts_cluster_diameter
repair_clock_nets
detailed_placement
estimate_parasitics -placement
set_propagated_clock [all_clocks]
if {[llength $columns]} {set_dont_touch $columns}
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
if {![design_is_routed] || $drc || $antennas} {error "Route failed"}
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
puts "Core area [expr {[$core dx] * [$core dy] / double($dbu * $dbu)}]"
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
