// Independently written YADAN reference. The button asserts reset asynchronously.
module yadan_blink(input clk, input key_n, output reg led);
    (* ASYNC_REG = "TRUE" *) reg [1:0] released;
    reg [22:0] phase;

    always @(posedge clk or negedge key_n) begin
        if (!key_n)
            released <= 2'b00;
        else
            released <= {released[0], 1'b1};
    end

    wire reset_n = released[1];
    always @(posedge clk or negedge reset_n) begin
        if (!reset_n) begin
            phase <= 0;
            led <= 0;
        end else if (phase == 23'd5999999) begin
            phase <= 0;
            led <= ~led;
        end else begin
            phase <= phase + 1'b1;
        end
    end
endmodule
