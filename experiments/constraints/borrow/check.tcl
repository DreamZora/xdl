# Synthetic board stimulus. The gate is not declared as a clock in Xumi.
read_liberty $::env(LIBFILE)
read_verilog mapped.v
link_design Transparent
set level $::env(LEVEL)
set scenario $::env(SCENE)
set fall [expr {$scenario eq "moved" ? 3 : 4}]
set edge {}
if {$level eq "low"} { set edge -clock_fall }
set window [expr {$level eq "low" ? 10 - $fall : $fall}]
set delay [expr {$scenario in {late unsafe} ? $window + 1 : 2}]
create_clock -name portgate -period 10 -waveform [list 0 $fall] [get_ports gate]
set_input_delay -clock portgate {*}$edge -max $delay [get_ports d]
set_input_delay -clock portgate {*}$edge -min 0.25 [get_ports d]
if {$scenario ne "missing"} {
    set_output_delay -clock portgate {*}$edge -max 1 [get_ports q]
    set_output_delay -clock portgate {*}$edge -min 0 [get_ports q]
}
set_input_transition 0.1 [get_ports d]
set_clock_transition 0.1 [get_clocks portgate]
set_load 0.05 [get_ports q]
puts "BEGIN $level $scenario"
foreach name {slot0/D slot0/Q} {
    set hits [get_pins $name]
    if {[llength $hits] != 1} {error "nonunique $name"}
    puts "PIN [get_full_name [lindex $hits 0]]"
}
switch -- $scenario {
    base - moved - late - missing {}
    limit {set_max_time_borrow 1 [get_pins slot0/D]}
    unsafe {set_max_time_borrow 8 [get_pins slot0/D]}
    wrong {set_max_time_borrow 1 [get_pins slot0/Q]}
    cut {set_false_path -from [get_ports d] -to [get_pins slot0/D]}
    per_edge {set_max_time_borrow -rise 1 [get_pins slot0/D]}
    default {error "unknown scene"}
}
check_setup -verbose
report_clock_properties
report_checks -path_delay min_max -group_count 20 -endpoint_count 8 -format full_clock_expanded -digits 6 -no_line_splits
report_worst_slack
puts "END $level $scenario"
