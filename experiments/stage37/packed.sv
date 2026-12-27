// The same pins drive the original models and the isolated stage 33a adapter.
`ifdef ADAPTED
  `define BUFFER board
  `define WRITE_PORT board
`else
  `define BUFFER DCCA
  `define WRITE_PORT TRELLIS_RAMW
`endif

module clock_probe;
    reg clk = 0;
    wire out;
    `BUFFER dut(.CLKI(clk), .CLKO(out));
    initial repeat (4) begin
        #1 $display("%b", out);
        clk = !clk;
    end
endmodule

module ram_probe;
    reg [7:0] pins;
    wire [7:0] value;
    `WRITE_PORT dut(
        .A0(pins[0]), .B0(pins[1]), .C0(pins[2]), .D0(pins[3]),
        .A1(pins[4]), .B1(pins[5]), .C1(pins[6]), .D1(pins[7]),
        .WADO0(value[0]), .WADO1(value[1]), .WADO2(value[2]), .WADO3(value[3]),
        .WDO0(value[4]), .WDO1(value[5]), .WDO2(value[6]), .WDO3(value[7])
    );
    integer i;
    initial for (i = 0; i < 256; i = i + 1) begin
        pins = i;
        #1 $display("%b", value);
    end
endmodule

module parameter_probe;
    TRELLIS_FF #(.SD("1")) ff();
    TRELLIS_COMB #(.WCKMUX("WCK")) lut();
    TRELLIS_IO #(.DATAMUX_MDDR("PADDO"), .DATAMUX_ODDR("PADDO")) pad();
endmodule
