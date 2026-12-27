module tb;
    reg s;
    wire [2:0] q;
    Condition dut(.s(s), .q(q));

    task check(input logic pin, input logic [2:0] expected);
        s = pin;
        #1;
        if (q !== expected)
            $fatal(1, "s=%b expected=%b actual=%b", pin, expected, q);
    endtask

    initial begin
        check(0, 3'd2);
        check(1, 3'd7);
        check(1'bx, 3'bx1x);
        check(1'bz, 3'bx1x);
        $display("PASS");
    end
endmodule
