module tb;
    reg [3:0] a, b, offset;
    reg [2:0] patch;
    reg signed_mode;
    wire valid;
    wire [2:0] old_field;
    wire [7:0] updated;
    ProductView dut(.*);

    reg [11:0] reference [0:65535];
    integer i;
    initial begin
        $readmemh("expected.hex", reference);
        for (i = 0; i < 65536; i = i + 1) begin
            {a, b, signed_mode, offset, patch} = i[15:0];
            #1;
            if ({valid, old_field, updated} !== reference[i])
                $fatal(1, "input %h expected %h observed %h", i[15:0],
                       reference[i], {valid, old_field, updated});
        end
        $display("checked 65536");
    end
endmodule
