// One lane of the structural control, independent of block-RAM inference.
module compare_bit;
    reg same, write, data, word;
    wire direct = (write && same) ? data : word;
    wire expanded = same ? ((data & write) | (word & ~write)) : word;
    integer i;
    initial begin
        for (i = 0; i < 16; i = i + 1) begin
            {same,write,data,word} = i;
            #1;
            if (direct !== expanded) $fatal(1, "two-state mismatch at %d", i);
        end
        {same,write,data,word} = 4'b1x11;
        #1;
        if (direct !== 1'b1 || expanded !== 1'bx) $fatal(1, "lost X witness");
        $display("matched 16 inputs, at 1x11 direct=%b expanded=%b", direct, expanded);
    end
endmodule
