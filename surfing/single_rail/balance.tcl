read_liberty $env(SR_LIB)
read_verilog stage.v
link_design stage
set_cmd_units -time ns
create_clock -name data -period 10
set_input_delay 0 -clock data [all_inputs]
set_input_transition $env(SR_SLEW) [all_inputs]
set_load $env(SR_LOAD) [all_outputs]
report_checks -path_delay min_max > timing.rpt
foreach inst [get_cells *] {
    set name [get_property $inst full_name]
    foreach arcset [[$inst liberty_cell] timing_arc_sets] {
        if {[$arcset role] ne "combinational"} { continue }
        set src [get_property [$arcset from] name]
        set dst [get_property [$arcset to] name]
        foreach a [$arcset timing_arcs] {
            puts "lib $name/$src $name/$dst [$a from_edge] [$a to_edge]"
        }
    }
    foreach pin [get_pins -of_objects $inst] {
        foreach e [get_timing_edges -from $pin] {
            if {[$e role] ne "combinational"} { continue }
            set src [get_property $pin full_name]
            set dst [get_property [$e to_pin] full_name]
            foreach a [$e timing_arcs] {
                puts "arc $src $dst [$a from_edge] [$a to_edge] [sta::timing_arc_disabled $e $a] [$e arc_delays $a]"
            }
        }
    }
}
