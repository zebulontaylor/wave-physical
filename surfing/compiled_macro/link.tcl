# Load a generated RV32 build from its output directory. The supply
# names bind terminals only. A parent mesh still needs metal connections.
set pdk $::env(SKY130HD)
set layout [llength [info commands read_lef]]
if {$layout} {
  read_lef $pdk/sky130hd.tlef
  read_lef $pdk/sky130hd_std_cell.lef
  read_lef macro.lef
}
read_liberty $pdk/sky130_fd_sc_hd__tt_025C_1v80.lib
read_liberty tt.lib
read_verilog mapped.v
link_design rv32_surf_retimed
if {$layout} {
  add_global_connection -net VDD -inst_pattern {^u_exec$} -pin_pattern {^VDD$} -power
  add_global_connection -net VSS -inst_pattern {^u_exec$} -pin_pattern {^VSS$} -ground
  global_connect
}
set inputs [get_pins -quiet u_exec/ext*]
set outputs [get_pins -quiet u_exec/out*]
if {[llength $inputs] != 65 || [llength $outputs] != 32 ||
    [llength [get_pins -quiet {u_exec/clk u_exec/clear}]] != 2} {
  error "missing compiled arithmetic pins"
}
puts "Linked 65 inputs and 32 outputs on u_exec"
