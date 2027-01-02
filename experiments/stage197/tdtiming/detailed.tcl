write_sdf -check_corner SLOW_FAST -file combined.sdf
report_timing_summary -ep_num 128 -path_num 1 -include_ignored -file endpoints.rpt
report_timing_summary -ep_num 128 -path_num 128 -include_ignored -file detailed.rpt
write_sdf -check_corner SLOW -file slow.sdf
write_sdf -check_corner FAST -file fast.sdf
foreach corner {SLOW FAST SLOW_FAST} {
    update_timing -mode final -check_corner $corner
    report_timing_summary -ep_num 128 -path_num 1 -include_ignored -file $corner.rpt
}
update_timing -mode final -enable_crpr false
report_timing_summary -ep_num 128 -path_num 1 -include_ignored -file disabled.rpt
update_timing -mode final -enable_crpr true
report_timing_summary -ep_num 128 -path_num 1 -include_ignored -file restored.rpt
foreach corner {SLOW FAST SLOW_FAST} {
    update_timing -mode final -check_corner $corner -enable_crpr true
    foreach count {1024 2048} {
        report_timing_summary -ep_num $count -path_num $count -include_ignored -file ${corner}-${count}.rpt
    }
}
