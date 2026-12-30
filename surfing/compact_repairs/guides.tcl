# Source after global routing and before detailed_route. FastRoute charges
# blocked or reserved tracks to usage. Snapshot them before reading guides.
proc compact_guide_repair {} {
    set grid [[ord::get_db_block] getGCellGrid]
    set xs [$grid getGridX]
    set ys [$grid getGridY]
    set out [open capacity.tsv w]
    puts $out $xs
    puts $out $ys
    foreach z {2 3 4 5} {
        set layer [[ord::get_db_tech] findLayer met$z]
        for {set x 0} {$x < [llength $xs]} {incr x} {
            for {set y 0} {$y < [llength $ys]} {incr y} {
                puts $out "$x $y $z [$grid getCapacity $layer $x $y] [$grid getUsage $layer $x $y]"
            }
        }
    }
    close $out
    puts [exec $::env(WIRE_PYTHON) -B guides.py .]
    read_guides repaired.guide
    write_guides imported.guide
    puts [exec $::env(WIRE_PYTHON) -B guides.py . --verify]
}
compact_guide_repair
