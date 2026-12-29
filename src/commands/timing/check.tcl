puts "BEGIN $identity"
read_liberty view.lib
foreach l [get_libs *] {puts "LIB [get_name $l]"}
read_verilog mapped.v
if {$crossing} {read_verilog board.v}
link_design $top
read_sdc design.sdc
if {!$crossing} {check_setup -verbose}
set sta_report_default_digits 6
report_clock_properties
write_sdc -digits 6 -no_timestamp effective.sdc
write_sdc -digits 12 -no_timestamp precise.sdc
if {!$crossing} {
    foreach c [all_registers -cells] {puts "REG [get_full_name $c]"}
    foreach c [get_clocks *] {
        set name [get_name $c]
        foreach r [all_registers -cells -rise_clock $name] {puts "RISE $name [get_full_name $r]"}
    }
    foreach c [get_ports *] {puts "PORT [get_full_name $c]"}
}

proc endpoint {name} {
    if {[string first / $name] == -1} {set p [get_ports $name]} else {set p [get_pins $name]}
    if {[llength $p] != 1} {error "expected one endpoint $name"}
    return $p
}
foreach {start finish} $pairs {
    set a [endpoint $start]
    set b [endpoint $finish]
    foreach kind {min max} {
        puts "CHECK $start $finish $kind"
        set args [list -from $a -to $b -path_delay $kind]
        set paths [find_timing_paths {*}$args]
        if {[llength $paths] == 0} {
            puts MISSING
        } else {
            if {[llength $paths] != 1} {error "ambiguous $start $finish $kind"}
            set p [lindex $paths 0]
            puts "OBSERVED [get_full_name [get_property $p startpoint]] [get_full_name [get_property $p endpoint]]"
            puts "PATH_SECONDS [$p data_arrival_time] [$p data_required_time] [$p slack]"
            report_checks {*}$args -digits 6 -no_line_splits
        }
    }
}
puts "DONE $identity"
