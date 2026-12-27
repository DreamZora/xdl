// Two independent drivers on a resolved net. Sample after the NBA update.
module tb;
    reg left_en, left, right_en, right, clk;
    wire bus;
    reg sampled;
    assign bus = left_en ? left : 1'bz;
    assign bus = right_en ? right : 1'bz;
    always @(posedge clk) sampled <= bus;

    task step;
        input [3:0] drivers;
        begin
            {left_en, left, right_en, right} = drivers;
            #1 clk = 1;
            #1;
            if ($test$plusargs("swap") && sampled === 1'bx)
                $display("%b z", bus);
            else if ($test$plusargs("swap") && sampled === 1'bz)
                $display("%b x", bus);
            else
                $display("%b %b", bus, sampled);
            clk = 0;
            #1;
        end
    endtask

    initial begin
        clk = 0;
        step(4'b1000); // left drives low
        step(4'b1111); // both drive high
        step(4'b1011); // disagreement
        step(4'b0101); // release
        step(4'b001x); // unknown data
        step(4'bx100); // unknown enable
        step(4'b0010); // known driver restores zero
        step(4'b0000); // release
        $finish(0);
    end
endmodule
