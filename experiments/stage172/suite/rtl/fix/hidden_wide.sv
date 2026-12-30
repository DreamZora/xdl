module tb;
    reg [71:0] first, second;
    wire [7:0] tag;
    wire [71:0] addr;
    wire [63:0] count;
    Trial dut(.*);

    task automatic check(input [143:0] bits);
        {first, second} = bits;
        #1;
        if ({tag, addr, count} !== bits)
            $fatal(1, "expected %h got tag/addr/count %h/%h/%h", bits, tag, addr, count);
    endtask

    initial begin
        for (integer i = 0; i < 144; i++) begin
            check(144'b1 << i);
            check(~(144'b1 << i));
        end
        $display("PASS");
        $finish;
    end
endmodule
