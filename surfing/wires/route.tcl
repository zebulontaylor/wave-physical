# The netlist already contains the pulse generators and distribution gates.
# Do not insert buffers, resize gates or run clock-tree synthesis.
set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
read_lef $pdk/sky130hd.tlef
read_lef cells.lef
read_liberty logic.lib
read_verilog graph.v
link_design wave_tile
source floorplan.tcl
source $pdk/sky130hd.tracks
add_global_connection -defer_connection -net VDD -inst_pattern .* -pin_pattern ^vdd$ -power
add_global_connection -defer_connection -net VSS -inst_pattern .* -pin_pattern ^vss$ -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE
add_pdn_stripe -grid grid -layer met1 -width 0.48 -pitch 10.88 -offset 0 -followpins
add_pdn_stripe -grid grid -layer met4 -width 1.600 -pitch 27.140 -offset 13.570
add_pdn_stripe -grid grid -layer met5 -width 1.600 -pitch 27.200 -offset 13.600
add_pdn_connect -grid grid -layers {met1 met4}
add_pdn_connect -grid grid -layers {met4 met5}
pdngen
set_routing_layers -signal met2-met5 -clock met3-met5
foreach adjustment $global_routing_layer_adjustments {
    set_global_routing_layer_adjustment {*}$adjustment
}
if {[file exists spines.tcl]} {source spines.tcl}
if {[file exists placement.tcl]} {
    source placement.tcl
} else {
    set opts [list -density $density]
    global_placement {*}$opts -skip_io
    place_pins -hor_layers met3 -ver_layers met2
    global_placement {*}$opts -routability_driven
    detailed_placement
}
check_placement -verbose
report_design_area
write_def placed.def
exec $::env(WIRE_PYTHON) -B clearance.py
if {[file exists place_only]} {
    puts "PLACEMENT checked=1"
    exit
}
set access_args {}
if {[file exists via_in_pin]} {
    # Only use this with via patches whose neighboring met3 enclosures
    # have sufficient clearance. This setting disables planar met2 access.
    set access_args {-via_access_layer met2 -via_in_pin_bottom_layer met2 \
                     -via_in_pin_top_layer met2 -min_access_points 1}
}
pin_access {*}$access_args
if {[file exists routing_reserve]} {
    set fp [open routing_reserve r]
    set reserve [string trim [read $fp]]
    close $fp
    foreach layer {met2 met3 met4 met5} {
        set_global_routing_layer_adjustment $layer $reserve
    }
}
global_route -guide_file route.guide -congestion_iterations 100 -verbose
report_wire_length -global_route -summary
detailed_route -no_pin_access -output_drc drc.rpt -verbose 1 {*}$access_args
puts "ROUTE routed=[design_is_routed] drc=[detailed_route_num_drvs]"
write_def routed.def
if {![design_is_routed] || [detailed_route_num_drvs] != 0} {
    error "incomplete routing"
}
report_wire_length -detailed_route -summary
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $pdk/sky130hd.rcx_rules
write_spef routed.spef
