module yadan_blink(  // xumi:../eg4/yadan_blink.xum:2:8
    input wire clk,  // xumi:3:8
    input wire key_n,  // xumi:3:23
    output wire led  // xumi:3:41
);
    reg [22:0] count;  // xumi:9:13
    reg lit;  // xumi:10:13
    (* ASYNC_REG = "TRUE" *) reg [1:0] xumi$sys$release;  // xumi:6:18
    always @(posedge clk or negedge key_n) begin
        if (!key_n) xumi$sys$release <= 2'b11;
        else xumi$sys$release <= {xumi$sys$release[0], 1'b0};
    end
    wire xumi$sys$reset = xumi$sys$release[1];
    wire tick;  // xumi:11:13
    wire [22:0] count$add = (count + 23'd1);  // xumi:12:39
    assign tick = (count == 23'd6249999);  // xumi:11:26
    assign led = lit;  // xumi:14:21
    always @(posedge clk or posedge xumi$sys$reset) begin  // xumi:6:18
        if (xumi$sys$reset) begin
            count <= 23'd0;  // xumi:9:49
            lit <= 1'd0;  // xumi:10:24
        end else begin
            count <= (tick ? 23'd0 : count$add);  // xumi:12:27
            lit <= (tick ? (!lit) : lit);  // xumi:13:25
        end
    end
endmodule
