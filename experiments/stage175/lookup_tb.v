`timescale 1ns/1ps
// Same input calendar and pin oracle as stage154. The physical RAM has a
// registered write port; compare its old read separately from any bypass.
module bench;
  reg clk, probe, rst, clear, step_in, we;
  reg [7:0] data;
  wire [15:0] product;
  wire seen;
  integer i, j, row, samples, writes;
  reg [15:0] words [0:255];
  reg [15:0] pair, expected;
  reg ready;
  reg [2:0] history;
  reg observe;
  lookup dut(.clk(clk), .probe(probe), .rst(rst), .clear(clear),
             .step_in(step_in), .we(we), .data(data), .product(product), .seen(seen));

  task check_output;
    begin
      if (product !== expected || seen !== history[2])
        $fatal(1, "cycle=%0d expected=%h/%b got=%h/%b", i, expected, history[2], product, seen);
      samples=samples+1;
    end
  endtask

`ifdef MAPPED
  // Address is unchanged in 256x16 mode; physical data lanes use reversed
  // four-bit indices. Never initialize the reference from the DUT.
  function [15:0] logical_order;
    input [15:0] physical_word;
    integer b;
    begin
      for (b=0; b<16; b=b+1)
        logical_order[b] = physical_word[{b[0],b[1],b[2],b[3]}];
    end
  endfunction

  integer write_edges, read_edges, committed, reads, holds;
  reg pending, raw_known;
  reg [7:0] pending_addr, address;
  reg [15:0] pending_word, raw;
  reg [15:0] stored [0:255];

  always @(posedge dut.\table.0.0 .WCLK) begin
    write_edges = write_edges+1;
    if (clk !== 1'b1 || write_edges != i+1 || dut.\table.0.0 .WE !== 1'b1 ||
        dut.\table.0.0 .WCLKE !== pending)
      $fatal(1, "cycle=%0d bad RAM write edge or enable", i);
    if (pending) begin
      if (dut.\table.0.0 .MASK !== 16'h0000 ||
          dut.\table.0.0 .WADDR[7:0] !== pending_addr ||
          logical_order(dut.\table.0.0 .WDATA) !== pending_word)
        $fatal(1, "cycle=%0d wrong physical write at row %0d", i, pending_addr);
      committed = committed+1;
    end
  end

  always @(posedge dut.\table.0.0 .RCLK) begin
    read_edges = read_edges+1;
    if (clk !== 1'b1 || read_edges != i+1 || dut.\table.0.0 .RE !== 1'b1)
      $fatal(1, "cycle=%0d bad RAM read edge", i);
    if (rst) begin
      // Reset clears the architectural read result, not the macro storage.
      raw_known = 0;
    end else begin
      if (dut.\table.0.0 .RCLKE !== step_in)
        $fatal(1, "cycle=%0d invalid physical read enable", i);
      if (step_in) begin
        if (dut.\table.0.0 .RADDR[7:0] !== address)
          $fatal(1, "cycle=%0d wrong physical read address", i);
        raw = stored[address];
        raw_known = 1;
        reads = reads+1;
      end else if (raw_known) begin
        holds = holds+1;
      end
    end
  end
`endif

  initial begin
    for (j=0; j<256; j=j+1) words[j] = (16'h9e37*j + 16'h5a91);
    samples=0; writes=0;
    clk=0; probe=0;
`ifdef MAPPED
    for (j=0; j<256; j=j+1) stored[j] = words[j];
    write_edges=0; read_edges=0; committed=0; reads=0; holds=0;
    pending=0; raw_known=0;
    if (dut.\table.0.0 .READ_MODE !== 0 || dut.\table.0.0 .WRITE_MODE !== 0)
      $fatal(1, "expected 256x16 macro");
`endif
    for (i=0; i<800; i=i+1) begin
      rst=(i==0 || i==502); clear=(i==0 || i==480);
      step_in=(i%19 != 3);
      we=i>=281 && i<529 && (i%24)<12;
      data=(13*i+42);
      observe=(i%2)==0 && (i<300 || i>=320);
      #2;
      if (i!=0) check_output;
`ifdef MAPPED
      address=row;
`endif
      if (observe) history = clear ? 3'b0 : {history[1:0],ready};
      if (rst) begin
        ready=0; row=0; expected=0; pair=0;
      end else begin
        ready=we;
        expected=pair[15:8]*pair[7:0];
        if (step_in) pair=words[row];
        if (we) begin
          words[row]=row*256+data; writes=writes+1;
        end
        if (step_in) row=(row+1)%256;
      end
      {clk,probe}={1'b1,observe}; #3; check_output;
`ifdef MAPPED
      if (write_edges != i+1 || read_edges != i+1)
        $fatal(1, "cycle=%0d missed RAM clock edge", i);
      if (raw_known && logical_order(dut.\table.0.0 .RDATA) !== raw)
        $fatal(1, "cycle=%0d RAM output expected=%h got=%h",
               i, raw, logical_order(dut.\table.0.0 .RDATA));
      // The macro's read used the old storage above. Commit only now,
      // after both clock monitors and the model's nonblocking assignments.
      if (pending) begin
        stored[pending_addr] = pending_word;
        if (logical_order(dut.\table.0.0 .memory[pending_addr]) !== pending_word)
          $fatal(1, "cycle=%0d physical write did not land at %0d", i, pending_addr);
      end
      pending=we && !rst;
      pending_addr=address;
      pending_word={address,data};
`endif
      {clk,probe}=2'b00; #2; check_output;
    end
`ifdef MAPPED
    if (pending || committed != writes || reads != 756 || holds != 42)
      $fatal(1, "incomplete RAM coverage writes=%0d reads=%0d holds=%0d", committed, reads, holds);
    for (j=0; j<256; j=j+1)
      if (logical_order(dut.\table.0.0 .memory[j]) !== words[j])
        $fatal(1, "wrong final RAM word at %0d", j);
`endif
    $display("PASS samples=%0d writes=%0d",samples,writes);
`ifdef MAPPED
    $display("RAM write_edges=%0d writes=%0d reads=%0d holds=%0d",write_edges,committed,reads,holds);
`endif
    $finish(0);
  end
endmodule
