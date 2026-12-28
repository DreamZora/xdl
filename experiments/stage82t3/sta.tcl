set pdk $::env(XDL_TEST_PDK)
read_lef $pdk/lef/sg13g2_tech.lef
read_lef $pdk/lef/sg13g2_stdcell.lef
read_liberty $::env(XDL_TEST_LIB)
read_verilog routed.v
link_design PatchTop
set prefix $::env(XDL_TEST_RUN)
read_sdc $::env(XDL_TEST_SDC)
set_propagated_clock [all_clocks]
if {$prefix eq "partial"} {
    read_spef partial.spef
} elseif {$prefix ne "omitted"} {
    read_spef routed.spef
}
report_parasitic_annotation -report_unannotated
check_setup -verbose
report_check_types -max_slew -max_capacitance -max_fanout -violators
foreach mode {min max} {
    report_checks -path_delay $mode -group_path_count 2000 -endpoint_path_count 1 -sort_by_slack -format json > $prefix.$mode.json
    report_checks -path_delay $mode -format full_clock_expanded -digits 6 > $prefix.$mode.rpt
}
puts "DONE STA"
