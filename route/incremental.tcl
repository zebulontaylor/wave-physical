# Operate on the loaded database. The mapped pin graph supplies only the changes
# so that untouched nets keep their existing clock and signal wires.
proc apply_changes {block} {
    set fp [open seed.edits r]
    while {[gets $fp row] >= 0} {
        lassign [split $row "\t"] operation name arg source output
        switch -- $operation {
            remove {
                set cell [$block findInst $name]
                set net [[$cell findITerm X] getNet]
                foreach pin [$net getITerms] {
                    set owner [$pin getInst]
                    if {[string match sky130_fd_sc_hd__diode_* [[$owner getMaster] getName]]} {
                        odb::dbInst_destroy $owner
                    }
                }
                odb::dbInst_destroy $cell
                odb::dbNet_destroy $net
            }
            resize {
                set master [[ord::get_db] findMaster $arg]
                if {![[$block findInst $name] swapMaster $master]} {
                    error "cannot resize $name to $arg"
                }
            }
            insert {
                set master [[ord::get_db] findMaster $arg]
                set cell [odb::dbInst_create $block $master $name]
                set net [odb::dbNet_create $block ${name}_x]
                [$cell findITerm X] connect $net
                # Start the delay at its load. Legalization finds nearby free sites.
                set sink [$block findInst $source]
                $cell setOrient [$sink getOrient]
                $cell setLocation {*}[$sink getLocation]
                $cell setPlacementStatus PLACED
            }
            connect {
                set pin [[$block findInst $name] findITerm $arg]
                set net [[[$block findInst $source] findITerm $output] getNet]
                if {[$pin getNet] ne "NULL"} {$pin disconnect}
                $pin connect $net
            }
            default {error "unknown seed operation $operation"}
        }
    }
    close $fp
}

set block [ord::get_db_block]
if {[$block getName] ne $top} {error "seed database has the wrong top"}
write_def seed.def
remove_fillers
write_verilog -sort -remove_cells sky130_fd_sc_hd__tapvpwrvgnd_1 seed.v
set_propagated_clock [all_clocks]
global_route -start_incremental -verbose
apply_changes $block
set_placement_padding -global -left 1 -right 1
detailed_placement
check_placement -verbose
global_route -end_incremental -verbose -guide_file route.guide -congestion_iterations 100
# Refresh access points after the global router stops tracking changes.
pin_access
