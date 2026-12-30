module tb;
    reg [15:0] first, second;
    wire [7:0] tag, count;
    wire [15:0] addr;
    Trial dut(.*);

    task automatic check(input [15:0] a, b, input [7:0] t, input [15:0] p, input [7:0] n);
        first = a;
        second = b;
        #1;
        if ({tag, addr, count} !== {t, p, n})
            $fatal(1, "first=%h second=%h: expected tag/addr/count %h/%h/%h got %h/%h/%h",
                   a, b, t, p, n, tag, addr, count);
    endtask

    initial begin
        check(16'h267f, 16'hb412, 8'hb4, 16'h1226, 8'h7f);
        check(16'h0100, 16'h0080, 8'h00, 16'h8001, 8'h00);
        check(16'h00ff, 16'h8100, 8'h81, 16'h0000, 8'hff);
        check(16'hffff, 16'hffff, 8'hff, 16'hffff, 8'hff);
        $display("PASS");
        $finish;
    end
endmodule
