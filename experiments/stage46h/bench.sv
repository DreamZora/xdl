module bench;
    reg [7:0] a, b;
    wire [15:0] product;
    reg [15:0] expected [0:65535];
    integer i;
    Mul8 dut(.a(a), .b(b), .product(product));
    initial begin
        $readmemh("expected.hex", expected);
        for (i=0; i<65536; i=i+1) begin
            {a, b} = i; #1;
            if (product !== expected[i])
                $fatal(1, "a=%0d b=%0d expected=%x actual=%x", a, b, expected[i], product);
        end
        $display("PASS 65536");
    end
endmodule
