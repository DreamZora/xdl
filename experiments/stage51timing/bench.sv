module bench;
    reg clk = 0, rst = 1;
    reg [7:0] a = 0, b = 0;
    wire [15:0] result;
    reg [15:0] expected [0:65535];
    integer i;
    Product dut(.*);
    task tick;
        begin #1; clk = 1; #1; clk = 0; #1; end
    endtask
    initial begin
        $readmemh("expected.hex", expected);
        tick;
        if (result !== 0) $fatal(1, "reset");
        rst = 0;
        for (i=0; i<=65536; i=i+1) begin
            {a,b} = i;
            tick;
            if (result !== (i ? expected[i-1] : 16'b0))
                $fatal(1, "input=%0d result=%x", i-1, result);
        end
        $display("PASS 65536");
    end
endmodule
