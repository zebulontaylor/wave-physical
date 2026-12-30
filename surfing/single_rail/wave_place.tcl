# Export legal rows and pin centers in database units. Include the taps as
# obstacles and leave the I/O pins fixed at their global placement locations.
proc wave_geometry {path} {
    global block logic dbu
    set out [open $path w]
    puts $out "dbu $dbu"
    foreach row [$block getRows] {
        set box [$row getBBox]
        puts $out "row [$box yMin] [$box xMin] [$box xMax] [$row getSpacing] [$row getOrient]"
    }
    foreach inst [$block getInsts] {
        set name [$inst getName]
        set box [$inst getBBox]
        puts $out "cell $name [$box xMin] [$box yMin] [$box getDX] [info exists logic($name)]"
        if {![info exists logic($name)]} {continue}
        foreach term [$inst getITerms] {
            set pin [[$term getMTerm] getName]
            if {$pin in {VPWR VPB VGND VNB}} {continue}
            set rect [$term getBBox]
            puts $out "pin $name $pin [$term getIoType] [$rect xCenter] [$rect yCenter]"
        }
    }
    foreach term [$block getBTerms] {
        if {[$term getSigType] in {POWER GROUND}} {continue}
        set rect [$term getBBox]
        puts $out "port [$term getName] [$term getIoType] [$rect xCenter] [$rect yCenter]"
    }
    close $out
}

proc wave_place {} {
    global block
    wave_geometry wave_before.tsv
    puts [exec $::env(SR_PYTHON) -B wave_place.py]
    set moves [open wave_moves.tsv r]
    while {[gets $moves line] >= 0} {
        lassign $line name x y
        set inst [$block findInst $name]
        $inst setLocation $x $y
    }
    close $moves
    wave_geometry wave_after.tsv
}
