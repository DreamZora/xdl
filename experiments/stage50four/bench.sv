module tb #(parameter A = 3, B = 5);
    reg [A-1:0] a;
    reg [B-1:0] b;
    wire [A+B-1:0] u, s;
    Products dut(.a(a), .b(b), .unsigned_full(u), .signed_full(s));
    integer fd;
    initial begin
        fd = $fopen("pairs.txt","r");
        if (!fd) $fatal(1);
        while ($fscanf(fd,"%b %b",a,b) == 2) begin
            #1;
            $display("%b %b %b %b",a,b,u,s);
        end
    end
endmodule
