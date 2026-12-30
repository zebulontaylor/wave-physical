set pdk $::env(SKY130HD)
source $pdk/sky130hd.vars
read_lef $pdk/sky130hd.tlef
read_lef $pdk/sky130hd_std_cell.lef
if {[file exists fast.lef]} {read_lef fast.lef}
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
if {[file exists fast.lib]} {read_liberty fast.lib}
read_verilog mapped.v
link_design dot4_sr
set block [ord::get_db_block]
set dbu [[ord::get_db_tech] getDbUnitsPerMicron]
set area 0
foreach inst [$block getInsts] {
    set logic([$inst getName]) 1
    set master [$inst getMaster]
    set area [expr {$area + [$master getWidth] * [$master getHeight]}]
}
set core [expr {ceil(sqrt($area / double($dbu * $dbu) / $::env(SR_UTIL)))}]
set ordered_pins {}
if {[file exists interface.json]} {
    set ordered_pins [list left $::env(SR_INPUTS) right $::env(SR_OUTPUTS) \
                          bottom $::env(SR_PHASES) top $::env(SR_EVALS)]
    # Leave room for a VDD/VSS stripe pair after row snapping and for
    # two met3 tracks per data pin on the longer bus.
    set core [expr {max($core, 46)}]
    foreach {side pins} $ordered_pins {
        set core [expr {max($core, ceil(1.36 * [llength $pins]))}]
    }
}
initialize_floorplan -site $site -die_area [list 0 0 [expr {$core+20}] [expr {$core+20}]] \
    -core_area [list 10 10 [expr {$core+10}] [expr {$core+10}]]
source $pdk/sky130hd.tracks
tapcell {*}$tapcell_args
source $pdk/sky130hd.pdn.tcl
pdngen
set_routing_layers -signal $global_routing_layers -clock $global_routing_clock_layers
foreach adjustment $global_routing_layer_adjustments {
    set_global_routing_layer_adjustment {*}$adjustment
}

# Place ports after the first pass so each phase input can follow its tree root.
set opts [list -density [expr {$::env(SR_UTIL) + 0.08}] -pad_left 1 -pad_right 1]
global_placement {*}$opts -skip_io
foreach {side pins} $ordered_pins {
    if {[llength $pins]} {
        set_io_pin_constraint -region $side:* -group -order -pin_names $pins
    }
}
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
foreach {side pins} $ordered_pins {
    set previous -1
    foreach pin $pins {
        set box [[$block findBTerm $pin] getBBox]
        set position [expr {$side in {left right} ? [$box yCenter] : [$box xCenter]}]
        if {$position <= $previous} {error "Out-of-order $side pin $pin"}
        set previous $position
    }
}
global_placement {*}$opts -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
check_placement -verbose
if {[file exists wave_place.json]} {
    source wave_place.tcl
    wave_place
    check_placement -verbose
}
write_def placed.def

# Keep the mapped pulse trees and their loads intact for transistor replay.
if {[file exists wave_route.json]} {source wave_route.tcl}
pin_access
if {[file exists wave_route.json]} {
    wave_route
} else {
    global_route -guide_file route.guide -congestion_iterations 100
}
detailed_route -no_pin_access -output_drc drc.rpt -verbose 1
set drc [detailed_route_num_drvs]
set antenna [check_antennas -report_file antenna.rpt]
puts "ROUTE routed=[design_is_routed] drc=$drc antenna=$antenna"
write_def design.def
if {![design_is_routed] || $drc || $antenna} {
    error "Inspect drc.rpt, antenna.rpt and route.log"
}
report_wire_length -detailed_route -summary
filler_placement $filler_cells
global_connect
check_placement -verbose
foreach rail {VDD VSS} {
    check_power_grid -net $rail -dont_require_terminals -error_file ${rail}.rpt
}
set cells [open cells.tsv w]
set pins [open pins.tsv w]
set rails 0
foreach inst [$block getInsts] {
    set master [$inst getMaster]
    set name [$inst getName]
    set box [$inst getBBox]
    set kind [expr {[info exists logic($name)] ? "logic" : "physical"}]
    puts $cells [join [list $kind $name [$master getName] [$inst getOrient] \
        [$box xMin] [$box yMin] [$box getDX] [$box getDY]] "\t"]
    foreach term [$inst getITerms] {
        set pin [[$term getMTerm] getName]
        set net [$term getNet]
        if {$net eq "NULL"} {error "Unconnected $name:$pin"}
        set signal [$net getName]
        if {$pin in {VPWR VPB VGND VNB}} {
            set expected [expr {$pin in {VPWR VPB} ? "VDD" : "VSS"}]
            if {$signal ne $expected} {error "Wrong rail at $name:$pin"}
            incr rails
        } else {
            puts $pins "$signal\t$name:$pin\t[$term getIoType]"
        }
    }
}
foreach port [$block getBTerms] {
    if {[$port getSigType] in {POWER GROUND}} {continue}
    set name [$port getName]
    if {![llength [$port getBPins]]} {error "Missing physical pin $name"}
    set direction [expr {[$port getIoType] eq "INPUT" ? "OUTPUT" : "INPUT"}]
    puts $pins "[[$port getNet] getName]\t$name\t$direction"
}
close $pins
close $cells
set stats [open layout.tsv w]
puts $stats "dbu $dbu"
puts $stats "rail_pins $rails"
foreach region {Core Die} {
    set box [$block get${region}Area]
    puts $stats "$region [$box dx] [$box dy]"
}
close $stats
write_def design.def
write_db design.odb
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $pdk/sky130hd.rcx_rules
write_spef design.spef
