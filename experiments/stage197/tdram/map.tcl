import_device eagle_s20.db -package EG4S20NG88 -speed NA
set_param flow thread 1
set_param gate pack_seq_in_io off
read_hdl -file ./input.v -top tdp
write_verilog ./elaborated.v
optimize_rtl
write_verilog ./rtl.v
optimize_gate
legalize_phy_inst
report_area -verbose -file ./gate.area
set area [open gate.area r]
set stats [read $area]
close $area
if {![regexp {#bram32k\s+1\s+out} $stats]} {error "expected one bram32k"}
write_verilog ./gate.v
set blocks [get_cells -filter {REF_NAME == EG_PHY_BRAM32K} -verbose]
report_property $blocks
report_cells $blocks -connection
