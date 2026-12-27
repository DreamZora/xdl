# Run each scenario in a fresh OpenSTA process. Do not use SDC selectors
# to enumerate expected paths. The Python driver supplies all endpoint pairs.
read_liberty $library
read_verilog mapped.v
link_design PipeAdd
read_sdc $sdc
set_input_transition $transition [get_ports {lhs[*] rhs[*]}]
set_load $load [get_ports {sum[*]}]
check_setup -verbose
foreach c [get_clocks *] {puts "CLOCK [get_name $c] [get_property $c period]"}
report_clock_properties
foreach c [all_registers -cells] {puts "REG [get_full_name $c]"}
foreach c [all_registers -rise_clock clk -cells] {puts "RISE [get_full_name $c]"}
foreach c [get_ports *] {puts "PORT [get_full_name $c]"}

proc endpoint {name} {
    if {[string first / $name] == -1} {set p [get_ports $name]} else {set p [get_pins $name]}
    if {[llength $p] != 1} {error "expected a unique endpoint $name"}
    return $p
}
set count 0
foreach {start finish} $pairs {
    set a [endpoint $start]
    set b [endpoint $finish]
    foreach mode {min max} {
        puts "CHECK $start $finish $mode"
        set paths [find_timing_paths -from $a -to $b -path_delay $mode]
        if {[llength $paths] == 0} {
            puts MISSING
        } else {
            set path [lindex $paths 0]
            set first [get_full_name [get_property $path startpoint]]
            set last [get_full_name [get_property $path endpoint]]
            puts "OBSERVED $first $last"
            report_checks -from $a -to $b -path_delay $mode -digits 6 -no_line_splits
        }
        incr count
    }
}
puts "END $count"
