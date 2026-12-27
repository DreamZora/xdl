// Compare stable outputs before and after each active edge in four-state RTL.
module tb #(parameter bit FALL = 0);
    reg clk = FALL;
    reg rst, re, raddr, we, waddr, wdata, mask;
    wire original, trial;
    Ref a(clk, rst, re, raddr, we, waddr, wdata, mask, original);
    Ram b(clk, rst, re, raddr, we, waddr, wdata, mask, trial);
    reg [3:0] quad = 4'bzx10;
    integer i, old, samples = 0;

    task tick;
        begin
            #1;
            if (original !== trial) $fatal(1, "pre %0d %b %b", samples, original, trial);
            clk = !FALL;
            #1;
            if (original !== trial) $fatal(1, "post %0d %b %b", samples, original, trial);
            clk = FALL;
            #1;
            samples = samples + 1;
        end
    endtask

    initial begin
        // No image, no startup reset. First read should stay unknown.
        {rst, re, raddr, we, waddr, wdata, mask} = {FALL, 6'b100000};
        tick();
        if (original !== 1'bx) $fatal(1, "first read was initialized");
        for (old = 0; old < 4; old = old + 1) begin
            for (i = 0; i < 16384; i = i + 1) begin
                // Plant one bit, read it, try an arbitrary transition, hold, reread.
                {rst, re, raddr, we, waddr, wdata, mask} = {FALL, 4'b0010, quad[old], 1'b1};
                tick();
                {rst, re, raddr, we, waddr, wdata, mask} = {FALL, 6'b100000};
                tick();
                if (original !== quad[old]) $fatal(1, "wrong old bit");
                {rst, re, raddr, we, waddr, wdata, mask} =
                    {quad[i[13:12]], quad[i[11:10]], quad[i[9:8]], quad[i[7:6]],
                     quad[i[5:4]], quad[i[3:2]], quad[i[1:0]]};
                tick();
                {rst, re, raddr, we, waddr, wdata, mask} = {FALL, 6'b000000};
                tick();
                {rst, re, raddr, we, waddr, wdata, mask} = {FALL, 6'b100000};
                tick();
            end
        end
        $display("checked %0d", samples);
    end
endmodule
