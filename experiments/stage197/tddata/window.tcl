# Query geometry only with a placed, routed design.
routing_resource_check -dump_dr_graph -ll x1y56 -ur x2y57
report_routing_resource -location x1y56 -wire_type -file routes.rpt
