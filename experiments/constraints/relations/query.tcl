read_liberty ../map.lib
read_verilog mapped.v
read_verilog ../$board.v
link_design ClockBoard
read_sdc $file
report_clock_properties
foreach c [get_clocks *] {puts "CLOCK [get_name $c] [get_property $c period]"}
foreach {label first last} $pairs {
    set a [get_pins $first]
    set b [get_pins $last]
    if {[llength $a] != 1 || [llength $b] != 1} {error "nonunique endpoints"}
    foreach mode {min max} {
        puts "QUERY $label $mode"
        set paths [find_timing_paths -from $a -to $b -path_delay $mode]
        if {[llength $paths] == 0} {
            puts MISSING
        } else {
            set path [lindex $paths 0]
            set src [get_full_name [get_property $path startpoint]]
            set dst [get_full_name [get_property $path endpoint]]
            puts "OBSERVED $src $dst"
            report_checks -from $a -to $b -path_delay $mode -digits 6 -no_line_splits
        }
    }
}
puts FINISHED
