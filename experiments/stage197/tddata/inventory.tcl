foreach cmd {query_current_package query_current_arch report_route_status report_routing_resource routing_resource_check write_pnl read_pnl import_pnl export_device report_nets report_cells} {
    puts "XUMI_COMMAND $cmd [llength [info commands $cmd]]"
}
if {[llength [info commands read_pnl]]} {
    read_pnl -help
    write_pnl -help
    report_route_status -help
    route -help
    routing_resource_check -help
    place -help
}
if {[llength [info commands query_current_package]]} {
    query_current_package -clock_io
}
