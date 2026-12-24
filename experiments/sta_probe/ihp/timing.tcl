read_liberty $::env(IHP_LIB)
read_verilog buffer_pair.v
link_design buffer_pair
create_clock -name io -period 0.7
set_input_delay -clock io -min 0 [get_ports x]
set_input_delay -clock io -max 0.2 [get_ports x]
set_output_delay -clock io -min 0 [get_ports y]
set_output_delay -clock io -max 0.2 [get_ports y]
set_input_transition 0.1 [get_ports x]
set_load 0.05 [get_ports y]
check_setup -verbose
report_checks -path_delay min_max -digits 5
