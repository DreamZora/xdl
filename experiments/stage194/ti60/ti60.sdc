# Core only. Compare with the selected PLL output in outflow/ti60.pt.sdc.
create_clock -name clk -period 40 [get_ports clk]
