# Preserve the routed datapath screen while replacing its 100 ps root slews.
rename set_input_transition original_transition
proc set_input_transition {value ports} {
    if {$value != 0.1} {error "unexpected source slew"}
    original_transition -rise $::env(RISE_NS) $ports
    original_transition -fall $::env(FALL_NS) $ports
    set ::applied 1
}
source [file join [file dirname [info script]] .. .. gate export.tcl]
if {![info exists applied]} {error "no clock transition override"}
