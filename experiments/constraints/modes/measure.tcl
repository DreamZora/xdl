# All modes have the same data connectivity. Each mode gets a fresh process.
if {[llength $bindings] > 2} {
    set tags {}
    foreach {tag file} $bindings {lappend tags $tag}
    define_corners {*}$tags
    foreach {tag file} $bindings {read_liberty -corner $tag $file}
} else {
    read_liberty [lindex $bindings 1]
}
foreach l [get_libs *] {puts "LIB [get_name $l]"}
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
    if {[llength $p] != 1} {error "not a unique endpoint $name"}
    return $p
}

foreach tag $queries {
    puts "VIEW $tag"
    set options {}
    if {$tag ne "worst" && [llength $bindings] > 2} {set options [list -corner $tag]}
    foreach {start finish} $pairs {
        set a [endpoint $start]
        set b [endpoint $finish]
        foreach kind {min max} {
            puts "CHECK $start $finish $kind"
            set args [list -from $a -to $b -path_delay $kind {*}$options]
            set paths [find_timing_paths {*}$args]
            if {[llength $paths] == 0} {
                puts MISSING
            } else {
                if {[llength $paths] != 1} {error "ambiguous $start $finish $kind"}
                set p [lindex $paths 0]
                set first [get_full_name [get_property $p startpoint]]
                set last [get_full_name [get_property $p endpoint]]
                puts "OBSERVED $first $last"
                report_checks {*}$args -digits 6 -no_line_splits
            }
        }
    }
    puts "ENDVIEW $tag"
}
puts "DONE $identity"
