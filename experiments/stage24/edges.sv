`timescale 1ps/1ps
module Edges;
    reg source = 0, release_n = 0;
    wire held, seen;
    XumiClockBoard board(.clk_src(source), .rst_src(!release_n), .rst_dst_n(release_n),
        .xumi_div_reset_n(release_n), .data_in(1'b1), .held_out(held), .seen_out(seen));
    always #5000 source = !source;
    always @(posedge source) if (release_n) $display("SOURCE %0d", $time);
    always @(posedge board.clk_dst) if (release_n) $display("RISE %0d", $time);
    always @(negedge board.clk_dst) if (release_n) begin
        $display("FALL %0d", $time);
        #1;
        $display("DATA %b%b", held, seen);
    end
    initial begin
        #10000 release_n = 1;
        #79000 $finish;
    end
endmodule
