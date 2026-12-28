module bench;
    reg clk, rst, valid_in, last, consume;
    wire ready_in, valid_out;
    wire [4:0] tag;
    integer i;
    reg [4:0] pins [0:1599];
    FrameTags dut(.clk(clk), .rst(rst), .valid_in(valid_in), .last(last), .consume(consume),
                  .ready_in(ready_in), .valid_out(valid_out), .tag(tag));
    initial begin
        $readmemb("inputs.txt", pins);
        for (i = 0; i < 1600; i = i + 1) begin
            {clk, rst, valid_in, last, consume} = pins[i];
            #1;
            $display("%b%b%b", ready_in, valid_out, tag);
        end
    end
endmodule
