read_liberty view.lib
foreach lib [get_libs *] {puts "LIB [get_name $lib]"}
read_verilog mapped.v
read_verilog board.v
link_design XumiClockBoard
read_sdc design.sdc
set sta_report_default_digits 6
report_clock_properties
write_sdc -digits 12 -no_timestamp effective.sdc

foreach {start end} $pairs {
    set first [get_pins $start]
    set last [get_pins $end]
    if {[llength $first] != 1 || [llength $last] != 1} {error "nonunique pin $start $end"}
    foreach mode {min max} {
        puts "QUERY $start $end $mode"
        set args [list -from $first -to $last -path_delay $mode]
        set matches [find_timing_paths {*}$args]
        if {[llength $matches] == 0} {
            puts MISSING
        } else {
            if {[llength $matches] != 1} {error "nonunique path $start $end"}
            set p [lindex $matches 0]
            puts "OBSERVED [get_full_name [get_property $p startpoint]] [get_full_name [get_property $p endpoint]]"
            puts "PATH_SECONDS [$p data_arrival_time] [$p data_required_time] [$p slack]"
            report_checks {*}$args -digits 6 -no_line_splits
        }
    }
}
puts "END $token"
