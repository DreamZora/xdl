import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
set_param gate pack_seq_in_io off
set_param place seed 1
read_hdl -file ./probe.v -top truth_probe
read_adc ./probe.adc
@SDC
optimize_rtl
optimize_gate
legalize_phy_inst
@SDC
report_area -io_info -file gate.area
write_verilog ./gate.v
place
route
report_area -io_info -file route.area
write_verilog ./route.v
write_pnl design.pnl -cro -v
write_sdf -check_corner SLOW_FAST -file route.sdf
bitgen -bit ./design.bit
