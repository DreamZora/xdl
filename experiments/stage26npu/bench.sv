`timescale 10ps/1ps
// Drive next address in the NBA region. The controller sees only the value
// captured by its flops, not the combinational output after the edge.
`ifdef MANUAL
module bench(input clk);
`else
module bench;
  reg clk = 0;
  always #500 clk = !clk;
`endif
  reg [281:0] requests [0:90000];
  integer row = 0;
  integer count;
  initial begin
    if (!$value$plusargs("count=%d", count)) $fatal;
    $readmemh("requests.hex", requests, 0, count-1);
  end

  reg [281:0] tx = '0;
  wire re, we;
  wire [3:0] ra, wa;
  wire [271:0] wd, rd;
  assign {re,ra,we,wa,wd} = tx;

`ifdef Xumi
  N5Partial ram(.clk(clk),.rst(row==0),.re(re),.we(we),.ra(ra),.wa(wa),.di(wd),.dout(rd));
`elsif FPGA
  nv_ram_rws_16x272 ram(.clk(clk),.re(re),.we(we),.ra(ra),.wa(wa),.di(wd),.dout(rd),.pwrbus_ram_pd(32'b0));
`else
  reg enabled = 0;
  always @(negedge clk) enabled <= re | we;
  wire gclk = clk & enabled;
  RAM_BANK_RAMDP_16X272_GL_M1_E2 ram(
    .RE(re),.WE(we),.RA(ra),.WA(wa),.WD(wd),.RD(rd),.CLK_R(gclk),.CLK_W(gclk),
    .IDDQ(1'b0),.SVOP(2'b0),.SLEEP_EN(8'b0),.RET_EN(1'b0),
    .clobber_flops(1'b0),.clobber_array(1'b0),.clobber_x(1'b0));
`endif
  reg valid = 0;
  reg [271:0] captured;
  always @(posedge clk) begin
    tx <= row < count ? requests[row] : '0;
    row <= row+1;
    valid <= re;
    if (valid) captured <= rd;
  end
  always @(negedge clk) begin
    if (row >= 3 && requests[row-3][281]) $display("READ %0d %x", row-3, captured);
    if (row == count+2) $finish;
  end
endmodule
