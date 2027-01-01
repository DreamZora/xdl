query_current_arch -x 0 -y 0 -file site.rpt
report_routing_resource -location x1y56 -wire_type -file routes.rpt
routing_resource_check -dump_dr_graph -ll x1y56 -ur x2y57
