read_liberty demo.lib
read_verilog demo.v
link_design demo

set period 5
set ports {fast slow}
switch -- $::env(CASE) {
    pass    { set period 7 }
    fail    {}
    missing { set ports fast }
    typo    { set ports {fast slwo} }
    cut     {}
    default { puts stderr "Unknown CASE"; exit 2 }
}

create_clock -name io -period $period
set_input_delay -clock io -min 0 [get_ports x]
set_input_delay -clock io -max 1 [get_ports x]
set targets [get_ports $ports]
set_output_delay -clock io -min 0 $targets
set_output_delay -clock io -max 1 $targets
if {$::env(CASE) eq "cut"} { set_false_path -to [get_ports slow] }

check_setup -verbose
report_checks -path_delay max -group_count 2 -format summary
report_worst_slack

# Query the expected ports independently of the possibly faulty selection.
set result [list matched [llength $targets]]
foreach port {fast slow} {
    foreach mode {min max} {
        set paths [find_timing_paths -to [get_ports $port] -path_delay $mode]
        set slack none
        if {[llength $paths]} {
            set slack [format %.2f [get_property [lindex $paths 0] slack]]
        }
        lappend result $port.$mode $slack
    }
}
puts $result
