read_liberty -max late.lib
read_liberty -min early.lib
read_verilog decoded.v
link_design stage

# Opening edge late, closing edge early, without common-path subtraction.
set_operating_conditions -analysis_type on_chip_variation
set sta_crpr_enabled 0
create_clock -name root -period 10 -waveform {0 5} [get_ports clk]
set_propagated_clock [get_clocks root]
set_min_pulse_width -high 0.020 [get_clocks root]
set_min_pulse_width -low 0.030 [get_clocks root]
set_input_delay -clock root -min 0.050 [get_ports d]
set_input_delay -clock root -max 0.100 [get_ports d]
set_output_delay -clock root -clock_fall -min -0.025 [get_ports q]
set_output_delay -clock root -clock_fall -max $output_max [get_ports q]

foreach side {max min} {
    puts "CHECK input.$side"
    report_checks -to [get_pins ff/D] -path_delay $side -format full_clock -digits 6 -no_line_splits
    puts "CHECK output.$side"
    report_checks -to [get_ports q] -path_delay $side -format full_clock -digits 6 -no_line_splits
}
puts "CHECK pulse"
report_pulse_width_checks -digits 6 -no_line_splits [get_pins ff/CK]
puts "END"
