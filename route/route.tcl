# Run from build/route/<top> with the OpenROAD test/sky130hd directory in SKY130HD.
set pdk $::env(SKY130HD)
set top [file tail [pwd]]
source $pdk/sky130hd.vars
# The platform variables refer to files relative to OpenROAD/test.
proc platform_file {path} {
    return [file join $::pdk [file tail $path]]
}

sta::set_thread_count 1
set seeded [expr {[info exists ::env(WAVE_SEED_ODB)] && $::env(WAVE_SEED_ODB) ne ""}]
if {$seeded} {
    read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
    read_db $::env(WAVE_SEED_ODB)
} else {
read_lef [platform_file $tech_lef]
read_lef [platform_file $std_cell_lef]
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog ../../$top/mapped.v
link_design $top
# Insert a noninverting delay chain before one register bank's clock subtree.
proc delay_bank_clock {bank count {drive 1}} {
    set block [ord::get_db_block]
    set master [[ord::get_db] findMaster sky130_fd_sc_hd__clkbuf_$drive]
    set source [$block findNet clk]
    set launches {}
    set captures {}
    foreach pin [$source getITerms] {
        set reg [$pin getInst]
        if {![string match sky130_fd_sc_hd__dfxtp_* [[$reg getMaster] getName]]} {
            error "non-register clock load [$reg getName]"
        }
        if {[llength [[[$reg findITerm D] getNet] getBTerms]]} {
            lappend launches $pin
        } elseif {[llength [[[$reg findITerm Q] getNet] getBTerms]]} {
            lappend captures $pin
        } else {
            error "unexpected midpoint register [$reg getName]"
        }
    }
    if {![llength $launches] || ![llength $captures]} {error "expected both register banks"}
    set pins $launches
    if {$bank eq "capture"} {set pins $captures}
    for {set i 0} {$i < $count} {incr i} {
        set stage [odb::dbInst_create $block $master wp_${bank}_delay_$i]
        [$stage findITerm A] connect $source
        set source [odb::dbNet_create $block wp_${bank}_clk_$i]
        [$stage findITerm X] connect $source
    }
    foreach pin $pins {
        $pin disconnect
        $pin connect $source
    }
    puts "Delayed $bank clock uses $count clkbuf_$drive stages for [llength $pins] registers."
    return $stage
}
set cts_args {}
if {[info exists ::env(WAVE_LAUNCH_STAGES)] && $::env(WAVE_LAUNCH_STAGES) > 0} {
    delay_bank_clock launch $::env(WAVE_LAUNCH_STAGES)
    # Keep CTS from adding compensating delay to the capture subtree.
    set cts_args {-no_insertion_delay}
}
if {[info exists ::env(WAVE_CAPTURE_STAGES)] && $::env(WAVE_CAPTURE_STAGES) > 0} {
    if {[llength $cts_args]} {error "delay only one register bank"}
    delay_bank_clock capture $::env(WAVE_CAPTURE_STAGES)
    set cts_args {-no_insertion_delay}
}
}

set clock_port clk
if {[info exists ::env(WAVE_CLOCK_PORT)]} {
    set clock_port $::env(WAVE_CLOCK_PORT)
}
create_clock -period 10 [get_ports $clock_port]
set_input_transition 0.1 [get_ports $clock_port]

if {!$seeded} {
# Both variants get the same die and core. OpenROAD snaps rows to the site grid.
set core 130
if {[info exists ::env(WAVE_CORE_UM)]} {
    set core $::env(WAVE_CORE_UM)
}
set die_edge [expr {$core + 20}]
set core_edge [expr {$core + 10}]
initialize_floorplan -site $site -die_area [list 0 0 $die_edge $die_edge] \
    -core_area [list 10 10 $core_edge $core_edge]
source [platform_file $tracks_file]
tapcell {*}$tapcell_args
source [platform_file $pdn_cfg]
pdngen
}

set_routing_layers -signal $global_routing_layers -clock $global_routing_clock_layers
foreach adjustment $global_routing_layer_adjustments {
    set_global_routing_layer_adjustment {*}$adjustment
}
source [platform_file $layer_rc_file]
set_wire_rc -signal -layer $wire_rc_layer
set_wire_rc -clock -layer $wire_rc_layer_clk
set_dont_use $dont_use

if {$seeded} {
    source incremental.tcl
} else {
set placement {-density 0.36 -pad_left 1 -pad_right 1}
global_placement {*}$placement -skip_io
place_pins -hor_layers $io_placer_hor_layer -ver_layers $io_placer_ver_layer
global_placement {*}$placement -routability_driven
set_placement_padding -global -left 1 -right 1
detailed_placement
estimate_parasitics -placement

# Keep the original non-clock cells and pins as the starting point for a
# second CTS pass. The new tree can still move cells during legalization.
if {[info exists ::env(WAVE_REFIT_CAPTURE)] && $::env(WAVE_REFIT_CAPTURE) eq "1"} {
    if {[llength $cts_args]} {error "cannot combine two clock delay plans"}
    set block [ord::get_db_block]
    set fp [open ../../$top/seed.tsv r]
    while {[gets $fp row] >= 0} {
        lassign $row name x y orient
        set inst [$block findInst $name]
        $inst setOrient $orient
        $inst setLocation $x $y
        $inst setPlacementStatus PLACED
    }
    close $fp
    set tap [delay_bank_clock capture 1 8]
    set core_rect [$block getCoreArea]
    $tap setLocation [expr {([$core_rect xMin] + [$core_rect xMax]) / 2}] \
                     [expr {([$core_rect yMin] + [$core_rect yMax]) / 2}]
    $tap setPlacementStatus PLACED
    detailed_placement
    estimate_parasitics -placement
    set cts_args {-no_insertion_delay}
}

# Preserve the mapped datapath for comparison. Only synthesize the clock tree.
clock_tree_synthesis {*}$cts_args -buf_list $cts_buffer -root_buf $cts_buffer \
    -sink_clustering_enable -sink_clustering_max_diameter $cts_cluster_diameter
repair_clock_nets
detailed_placement
check_placement -verbose
set_propagated_clock [all_clocks]

pin_access
global_route -guide_file route.guide -congestion_iterations 100
}
# Diode placement can change the routed geometry. Recheck both rules after rerouting.
for {set pass 0} {$pass <= 4} {incr pass} {
    detailed_route -no_pin_access -output_drc drc.rpt -verbose 0
    set antennas [check_antennas -report_file antenna.rpt]
    if {!$antennas || $pass == 4} {break}
    repair_antennas
}
set drc [detailed_route_num_drvs]
puts "ROUTE top=$top routed=[design_is_routed] drc=$drc antenna=$antennas"
if {![design_is_routed] || $drc || $antennas} {
    error "Inspect routing violations in drc.rpt, antenna.rpt and openroad.log"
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
read_spef routed.spef
report_parasitic_annotation -report_unannotated
report_checks -path_delay min_max -format full_clock_expanded -digits 4
report_check_types -max_slew -max_capacitance -max_fanout -violators
report_clock_skew -digits 4
