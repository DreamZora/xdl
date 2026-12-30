// A receiver-only bench. Inputs and expected group results are literal.
module tb;
    reg clk, rst, active, take, tail;
    reg [7:0] payload;
    wire pulse;
    wire [7:0] code;
    integer cycle;
    reg [8:0] previous;

    receiver dut(.clk(clk), .rst(rst), .active(active), .take(take),
                 .tail(tail), .payload(payload), .pulse(pulse), .code(code));

    task tick(input [3:0] controls, input [7:0] data,
              input publish, input [7:0] sum, input [7:0] parity);
        reg [8:0] wanted;
        begin
            cycle = cycle + 1;
            {rst, active, take, tail} = controls;
            payload = data;
`ifdef BLUE
            wanted = {publish, parity};
`else
            wanted = {publish, sum};
`endif
            #1;
            if (cycle > 1 && {pulse, code} !== previous)
                $fatal(1, "cycle=%0d before expected=%h actual=%h", cycle, previous, {pulse, code});
            clk = 1;
            #1;
            if ({pulse, code} !== wanted)
                $fatal(1, "cycle=%0d after expected=%h actual=%h", cycle, wanted, {pulse, code});
            previous = wanted;
            clk = 0;
            #1;
        end
    endtask

    initial begin
        clk = 0;
        cycle = 0;
        tick(4'b1111, 8'hff, 0, 0, 0);
        tick(4'b0110, 8'h21, 0, 0, 0);
        tick(4'b0100, 8'hfe, 0, 0, 0);  // middle blocked
        tick(4'b0110, 8'hfe, 0, 0, 0);
        tick(4'b0011, 8'h5a, 0, 0, 0);  // no offer
        tick(4'b0101, 8'h63, 0, 0, 0);  // tail blocked
        tick(4'b0111, 8'h63, 1, 8'h82, 8'hbc);
        tick(4'b0110, 8'ha1, 0, 8'h82, 8'hbc);
        tick(4'b0110, 8'h7c, 0, 8'h82, 8'hbc);
        tick(4'b0111, 8'hf0, 1, 8'h0d, 8'h2d);
        tick(4'b0110, 8'h67, 0, 8'h0d, 8'h2d);
        tick(4'b0110, 8'h88, 0, 8'h0d, 8'h2d);
        tick(4'b1111, 8'hff, 0, 0, 0);  // reset wins over the tail
        tick(4'b0110, 8'h19, 0, 0, 0);
        tick(4'b0110, 8'h8c, 0, 0, 0);
        tick(4'b0111, 8'h3d, 1, 8'he2, 8'ha8);
        tick(4'b0010, 8'h00, 0, 8'he2, 8'ha8);
        $display("PASS %0d", cycle);
    end
endmodule
