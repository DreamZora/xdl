module tb;
    reg [4:0] first, second;
    wire [3:0] tag;
    wire [4:0] addr;
    wire count;
    Trial dut(.*);

    initial begin
        for (integer i = 0; i < 1024; i++) begin
            {second, first} = i[9:0];
            #1;
            if ({tag, addr, count} !== i[9:0])
                $fatal(1, "expected %b got tag/addr/count %b/%b/%b", i[9:0], tag, addr, count);
        end
        $display("PASS");
        $finish;
    end
endmodule
