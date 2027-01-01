import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
set_param gate pack_seq_in_io off
set_param place seed 1
read_hdl -file ./sample.v -top init_probe
read_adc ./top.adc
read_sdc ./top.sdc
optimize_rtl
optimize_gate
legalize_phy_inst
read_sdc ./top.sdc
report_area -io_info -file gate.area
write_verilog ./gate.v
place
route
report_area -io_info -file route.area
write_verilog ./route.v
bitgen -bit ./design.bit
