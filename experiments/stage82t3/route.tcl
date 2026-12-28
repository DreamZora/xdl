set pdk $::env(XDL_TEST_PDK)
read_lef $pdk/lef/sg13g2_tech.lef
read_lef $pdk/lef/sg13g2_stdcell.lef
read_liberty $pdk/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_verilog tied.v
link_design PatchTop
read_sdc base.sdc
initialize_floorplan -site CoreSite -die_area {0 0 260 260} -core_area {20 20 240 240}
source $pdk/make_tracks.tcl
source $pdk/setRC.tcl
add_global_connection -net VDD -inst_pattern .* -pin_pattern ^VDD$ -power
add_global_connection -net VSS -inst_pattern .* -pin_pattern ^VSS$ -ground
global_connect
source $pdk/pdn.tcl
pdngen
set_routing_layers -signal Metal2-Metal5 -clock Metal2-Metal5
place_pins -hor_layers Metal3 -ver_layers Metal2
global_placement -density 0.52
detailed_placement
check_placement -verbose
estimate_parasitics -placement
repair_design
detailed_placement
clock_tree_synthesis -root_buf sg13g2_buf_8 -buf_list {sg13g2_buf_4 sg13g2_buf_8 sg13g2_buf_16} -sink_clustering_enable -distance_between_buffers 50 -branching_point_buffers_distance 30 -dont_use_dummy_load
global_connect
detailed_placement
check_placement -verbose
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_timing -hold -hold_margin 0.18 -max_buffer_percent 75
repair_design
global_connect
detailed_placement
check_placement -verbose
global_route -guide_file route.guide
detailed_route -output_drc route.drc
write_def routed.def
write_db routed.odb
write_verilog routed.v
report_design_area
define_process_corner -ext_model_index 0 typical
set_extraction_rules_file $pdk/IHP_rcx_patterns.rules
extract_parasitics
write_spef routed.spef
puts "DONE RCX"
