// Yosys has proved there is exactly one block and named it memory0.
module ram_audit;
    ram_dut dut();
    wire [4095:0] init_bits = {
        dut.memory0.INIT_F, dut.memory0.INIT_E, dut.memory0.INIT_D, dut.memory0.INIT_C,
        dut.memory0.INIT_B, dut.memory0.INIT_A, dut.memory0.INIT_9, dut.memory0.INIT_8,
        dut.memory0.INIT_7, dut.memory0.INIT_6, dut.memory0.INIT_5, dut.memory0.INIT_4,
        dut.memory0.INIT_3, dut.memory0.INIT_2, dut.memory0.INIT_1, dut.memory0.INIT_0
    };
`ifdef ROUTED
    ram_timing timing();
`endif

    task automatic check_image;
        string path, hex;
        integer fd, row, lane, idx, offset, c, digits;
        reg [15:0] word;
        begin
            if (!$value$plusargs("image=%s", path)) $fatal(1, "E_RAM missing image");
            fd = $fopen(path, "r");
            if (!fd) $fatal(1, "E_RAM cannot open %s", path);
            hex = "0123456789ABCDEF";
            for (row = 0; row < 256; row = row + 1) begin
                digits = 0;
                word = 0;
                c = $fgetc(fd);
                while (c != 10 && c != 13 && c != -1) begin
                    if (c >= "0" && c <= "9") word = (word << 4) | (c - "0");
                    else if (c >= "A" && c <= "F") word = (word << 4) | (10 + c - "A");
                    else if (c >= "a" && c <= "f") word = (word << 4) | (10 + c - "a");
                    else $fatal(1, "E_RAM non-hex image byte at row=%0d", row);
                    digits = digits + 1;
                    c = $fgetc(fd);
                end
                if (c == 13) c = $fgetc(fd);
                if (digits < 1 || digits > 4 || (c != 10 && c != -1))
                    $fatal(1, "E_RAM expected one 16-bit word at row=%0d", row);
                for (lane = 0; lane < 16; lane = lane + 1) begin
                    // Physical lane order is the bit reversal of the logical bit index.
                    idx = {lane[0], lane[1], lane[2], lane[3]};
                    offset = row * 16 + lane;
                    if (word[idx] !== init_bits[offset])
                        $fatal(1, "E_RAM INIT_%c[%0d] row=%0d bit=%0d expected=%b actual=%b",
                            hex[row / 16], offset % 256, row, idx, word[idx], init_bits[offset]);
                end
            end
            if ($fgetc(fd) != -1) $fatal(1, "E_RAM image exceeds 256 words");
            $fclose(fd);
        end
    endtask

    initial begin
        #1;
        if (dut.memory0.READ_MODE !== 0 || dut.memory0.WRITE_MODE !== 0)
            $fatal(1, "E_RAM expected 256x16 read and write");
        check_image;
`ifdef ROUTED
        if (dut.memory0.NEG_CLK_R !== 0 || dut.memory0.NEG_CLK_W !== 0)
            $fatal(1, "E_RAM expected rising read and write clocks");
        timing.check(init_bits);
`else
        $display("{\"status\":\"inspected\",\"cell\":\"SB_RAM40_4K\",\"count\":1,\"known_bits\":4096,\"image_checked\":true,\"functional_replay\":\"not_run\"}");
`endif
    end
endmodule
