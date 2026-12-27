# Record the actual Tcl arguments after substitution. These are stubs,
# not a Vivado design database. Only run this on the generated test inputs.
set f [open [lindex $argv 0] r]
set text [read $f]
close $f
set child [interp create -safe]
interp eval $child {
    set calls {}
    proc get_ports {pin} {return "port:$pin"}
    proc get_clocks {clk} {return "clock:$clk"}
    proc create_clock {nameflag name periodflag period waveflag waveform port} {
        if {$nameflag ne "-name" || $periodflag ne "-period" || $waveflag ne "-waveform"
            || [llength $waveform] != 2} {error "unexpected clock options"}
        lappend ::calls [join [list clock $name $period {*}$waveform $port] "\t"]
    }
    proc delay {direction flag clock side value port} {
        if {$flag ne "-clock" || $side ni {-min -max}} {error "unexpected delay options"}
        lappend ::calls [join [list $direction $clock $side $value $port] "\t"]
    }
    proc set_input_delay {args} {delay input {*}$args}
    proc set_output_delay {args} {delay output {*}$args}
}
interp eval $child $text
puts [join [interp eval $child {set calls}] "\n"]
