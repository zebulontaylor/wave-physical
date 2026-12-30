source [file join [file dirname [info script]] .. clock measure.tcl]

report_checks -to [get_pins sensor_launch/D] -path_delay min_max -digits 6 \
    -fields {slew cap} -format full_clock_expanded > probe.rpt
report_checks -from [get_pins sensor_sample*/Q] -group_path_count 2 -path_delay min_max \
    -digits 6 -fields {slew cap} -format full_clock_expanded > taps.rpt
