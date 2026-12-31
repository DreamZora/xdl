// Only the top-level wiring is handwritten. Both FIFOs use Xumi's actual RTL.
module Chain(
    input wire clk, rst, valid_in, input wire [7:0] data_in, input wire ready_out,
    output wire ready_in, valid_out, output wire [7:0] data_out
);
    wire valid, ready;
    wire [7:0] data;
    Fifo2 a(.clk(clk), .rst(rst), .valid_in(valid_in), .data_in(data_in),
            .ready_out(ready), .ready_in(ready_in), .valid_out(valid), .data_out(data));
    Fifo2 b(.clk(clk), .rst(rst), .valid_in(valid), .data_in(data),
            .ready_out(ready_out), .ready_in(ready), .valid_out(valid_out), .data_out(data_out));
endmodule
