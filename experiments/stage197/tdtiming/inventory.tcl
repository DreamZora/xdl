foreach cmd {write_sdf report_timing report_timing_summary report_timing_path report_timing_ignored} {
    puts "XUMI_COMMAND $cmd [llength [info commands $cmd]]"
}
write_sdf -check_corner SLOW_FAST -file combined.sdf
if {[llength [info commands help]]} {
    help report_timing
    help write_sdf
    help report_timing_summary
}
