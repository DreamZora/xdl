module tb;
    localparam W = 67;
    localparam IDLE = 0, A = 1, B = 2;
    reg clk = 0, rst, a_valid, a_last, b_valid, b_last, out_ready;
    reg [W-1:0] a_data, b_data;
    wire a_ready, b_ready, out_valid, out_last, out_b;
    wire [W-1:0] out_data;
    Trial dut(.*);

    integer cycle = 0;
    wire [W+4:0] pins = {a_ready, b_ready, out_valid, out_b, out_last, out_data};
    task check_pins(input integer src, input bit post);
        reg [W+4:0] wanted;
        case (src)
            A: wanted = {out_ready, 3'b010, a_last, a_data};
            B: wanted = {1'b0, out_ready, 2'b11, b_last, b_data};
            IDLE: wanted = '0;
        endcase
        if (pins !== wanted)
            $fatal(1, "cycle=%0d post=%b {a_ready,b_ready,valid,b,last,data}: expected %b got %b",
                   cycle, post, wanted, pins);
    endtask

    task tick(input bit reset, input [1:0] a, input [W-1:0] ad,
              input [1:0] b, input [W-1:0] bd, input bit take,
              input integer pre_src, post_src);
        rst = reset;
        {a_valid, a_last, a_data} = {a, ad};
        {b_valid, b_last, b_data} = {b, bd};
        out_ready = take;
        #1;
        if (cycle != 0) check_pins(pre_src, 0);
        clk = 1;
        #1;
        check_pins(post_src, 1);
        clk = 0;
        #1;
        cycle = cycle + 1;
    endtask

    initial begin
        // rst, {valid,last} and data per source, ready, source before/after edge
        tick(1, 2'b00, '0, 2'b00, '0, 0, IDLE, IDLE);
        tick(0, 2'b11, 67'h4_00000000_00000001, 2'b10, '1, 1, A, B);
        tick(0, 2'b11, 67'h3_ffffffff_ffffffff, 2'b10, '1, 1, B, B);
        tick(0, 2'b11, 67'h3_ffffffff_ffffffff, 2'b11, '0, 0, B, B);
        tick(1, 2'b11, 67'h3_ffffffff_ffffffff, 2'b11, '0, 0, B, A);
        tick(0, 2'b11, '1, 2'b11, 67'h4_00000000_00000000, 1, A, B);
        tick(0, 2'b01, '1, 2'b11, 67'h4_00000000_00000000, 1, B, B);
        tick(0, 2'b10, '0, 2'b11, 67'h1_00000000_00000000, 1, A, A);
        tick(0, 2'b00, '1, 2'b11, 67'h1_00000000_00000000, 1, IDLE, IDLE);
        tick(0, 2'b10, 67'h2_aaaabbbb_ccccdddd, 2'b11, 67'h1_00000000_00000000, 0, A, A);
        tick(0, 2'b10, 67'h2_aaaabbbb_ccccdddd, 2'b11, 67'h1_00000000_00000000, 1, A, A);
        tick(0, 2'b11, '1, 2'b11, 67'h1_00000000_00000000, 1, A, B);
        tick(0, 2'b11, '0, 2'b11, 67'h1_00000000_00000000, 1, B, A);
        tick(0, 2'b11, '0, 2'b11, '1, 0, A, A);
        tick(0, 2'b11, '0, 2'b11, '1, 1, A, B);
        tick(0, 2'b00, '0, 2'b11, '1, 1, B, B);
        tick(0, 2'b00, '1, 2'b11, '0, 0, B, B);
        tick(0, 2'b11, '1, 2'b11, '0, 0, B, B);
        tick(0, 2'b11, '1, 2'b11, '0, 1, B, A);
        tick(0, 2'b11, '1, 2'b00, '1, 1, A, A);
        $display("PASS");
        $finish;
    end
endmodule
