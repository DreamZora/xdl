# Executed only by the separately installed TD. Times are synchronous Tcl call spans.
set trace [open phases.tsv {WRONLY CREAT EXCL}]
proc measure {name script} {
    global trace
    puts $trace "$name\tstart"
    flush $trace
    set begin [clock microseconds]
    uplevel 1 $script
    puts $trace "$name\t[expr {[clock microseconds] - $begin}]"
    flush $trace
}

# SWUG105: presets belong to project runs. Export from this installation;
# apply only the parameter assignments, never evaluate the file as a script.
proc preset {file} {
    set stream [open $file r]
    while {[gets $stream line] >= 0} {
        if {![regexp {^set_param (rtl|gate|place|route) (\w+) (\w+)$} $line]} {
            error "unexpected TD strategy syntax"
        }
        set_param {*}[lrange $line 1 end]
    }
    close $stream
}

measure strategies {
    create_project opts ./ -family eg4 -device EG4S20NG88 -speed $env(GRADE)
    set_strategy -run syn_1 $env(SYN)
    set_strategy -run phy_1 $env(PHY)
    export_strategy -name $env(SYN) -syn true -file ./syn.txt
    export_strategy -name $env(PHY) -syn false -file ./phy.txt
    close_project
}
measure import_device {
    # create_project alone can silently substitute NA even for invalid grades.
    import_device eagle_s20.db -package EG4S20NG88 -speed $env(GRADE)
}
measure settings {
    preset syn.txt
    preset phy.txt
    set_param flow thread 1
    set_param flow qor_monitor on
    set_param rtl directive:async_reg on
    set_param place async_reg on
    # This is the placement command emitted by TD's multi-seed run.
    set_param place seed $env(SEED)
    report_param -detail
}
measure read_hdl {read_hdl -file ./top.v -top $env(MODEL)}
measure constraints {
    read_adc ./top.adc
    read_sdc ./top.sdc
}
measure optimize_rtl {optimize_rtl}
measure optimize_gate {optimize_gate}
measure legalize_phy_inst {legalize_phy_inst}
measure gate_reports {
    read_sdc ./top.sdc
    report_qor -step gate -file gate_report.qor
    report_area -io_info -file gate.area
    get_cells -filter {ASYNC_REG == true} -verbose
}
measure place {place}
measure place_reports {
    report_qor -step place -file place_report.qor
    report_area -io_info -file place.area
}
measure route {route}
measure route_reports {
    report_qor -step route -file route_report.qor
    report_area -io_info -file route.area
    report_param -detail
}
measure final_sta {
    update_timing -mode final
    check_timing -verbose -file checks.rpt
    report_timing_summary -include_ignored -file final.rpt
    report_timing_exception -file exceptions.rpt
    report_timing_ignored -file ignored.rpt
    report_clock_summary -file clocks.rpt
}
measure bitgen {bitgen -bit ./design.bit}
close $trace
