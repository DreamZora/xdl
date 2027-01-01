import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
set_param place seed 1
read_hdl -file ./probe.v -top truth_probe
read_adc ./truth.adc
optimize_rtl
optimize_gate
legalize_phy_inst
report_area -io_info -file gate.area
write_verilog ./gate.v
place
route
report_area -io_info -file route.area
write_verilog ./route.v
set block [get_cells -filter {REF_NAME == EG_PHY_MSLICE} -verbose]
report_property $block
report_cells $block -connection -pin_loc
report_nets [get_nets *] -connection
report_property [get_nets *]
write_sdf -check_corner SLOW_FAST -file route.sdf
bitgen -bit ./design.bit
