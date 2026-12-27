read_liberty map.lib
read_verilog mapped.v
link_design PipeAdd
read_sdc $scene.sdc
write_sdc -no_timestamp -digits 6 $scene.effective
report_clock_properties
set i 0
foreach {port pin} $pairs {
    set data [get_ports $port]
    set reg [get_pins $pin]
    if {[llength $data] != 1 || [llength $reg] != 1} {error "endpoint mismatch"}
    if {[string match "sum*" $port]} {set endpoint $data} else {set endpoint $reg}
    puts "BIT $port $pin"
    report_checks -to $endpoint -group_count 32 -endpoint_count 32 -path_delay min_max \
                  -digits 6 -no_line_splits
    incr i
}
puts "END $i"
