module tb;
    reg [3:0] first, second;
    wire tag;
    wire [3:0] addr;
    wire [2:0] count;
    Trial dut(.*);

    initial begin
        for (integer i = 0; i < 256; i++) begin
            {first, second} = i[7:0];
            #1;
            if ({tag, addr, count} !== i[7:0])
                $fatal(1, "expected %b got tag/addr/count %b/%b/%b", i[7:0], tag, addr, count);
        end
        $display("PASS");
        $finish;
    end
endmodule
