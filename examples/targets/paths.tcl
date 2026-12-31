read_liberty $::env(VIEW)
read_verilog $::env(NETLIST)
link_design demo

create_clock -name io -period 5
set_input_delay  -clock io -min 0 [get_ports x]
set_input_delay  -clock io -max 1 [get_ports x]
set_output_delay -clock io -min 0 [get_ports {fast slow}]
set_output_delay -clock io -max 1 [get_ports {fast slow}]
check_setup -verbose

foreach port {fast slow} {
    set endpoint [get_ports $port]
    set paths [find_timing_paths -to $endpoint -path_delay max]
    if {![llength $paths]} {
        puts stderr "Missing path to $port"
        exit 1
    }
    set slack [get_property [lindex $paths 0] slack]
    puts [format "%s: %.2f ns" $port $slack]
}
