// External RTL alternative for dual_port[D=256]. Request A uses the low bits.
module xc7_pair(
    input clk, rst,
    input [1:0] re, we,
    input [15:0] addr,
    input [31:0] data,
    input [3:0] mask,
    output [1:0] grant,
    output collision,
    output [31:0] q
);
    wire same = addr[7:0] == addr[15:8];
    wire [3:0] request = mask & {{2{we[1]}}, {2{we[0]}}} & {4{!rst}};
    assign collision = same && |(request[3:2] & request[1:0]);
    assign grant = {|request[3:2], |request[1:0]} & {2{!collision}};

    // Equal addresses use just port A. Fold disjoint bytes into its word;
    // issue no write on B and steer its unused read to a different row.
    wire [7:0] a = addr[7:0];
    wire [7:0] b = addr[15:8] ^ {7'd0, same};
    wire [1:0] fold = {2{same}} & request[3:2];
    wire [1:0] write_a = (request[1:0] | fold) & {2{!collision}};
    wire [1:0] write_b = request[3:2] & {2{!same}};
    wire [15:0] word_a = {fold[1] ? data[31:24] : data[15:8],
                          fold[0] ? data[23:16] : data[7:0]};

    (* ram_style = "block" *) reg [15:0] mem [0:255];
    reg [15:0] old_a, old_b;
    always @(posedge clk) begin
        old_a <= mem[a];
        if (write_a[0]) mem[a][7:0]  <= word_a[7:0];
        if (write_a[1]) mem[a][15:8] <= word_a[15:8];
    end
    always @(posedge clk) begin
        old_b <= mem[b];
        if (write_b[0]) mem[b][7:0]  <= data[23:16];
        if (write_b[1]) mem[b][15:8] <= data[31:24];
    end

    // A write may update the primitive output even while the caller holds q.
    reg [31:0] held;
    reg [1:0] use_read;
    reg use_a;
    always @(posedge clk) begin
        held <= rst ? 32'b0 : q;
        use_read <= rst ? 2'b0 : re;
        use_a <= same;
    end
    assign q[15:0] = use_read[0] ? old_a : held[15:0];
    assign q[31:16] = use_read[1] ? (use_a ? old_a : old_b) : held[31:16];
endmodule
