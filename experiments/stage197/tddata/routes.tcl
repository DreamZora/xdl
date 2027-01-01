# Read-only reports on the completed design, never a programming operation.
report_route_status -drc -file status.rpt
write_pnl design.pnl -cro -v
query_current_arch -x 1 -y 56 -file site.rpt
report_routing_resource -location x1y56 -wire_type -file routes.rpt
routing_resource_check -dump_dr_graph -ll x1y56 -ur x2y57
