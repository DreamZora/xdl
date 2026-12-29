// Match the nextpnr 0.9 integer-ps SDF with the installed IceStorm HX1K table.
// Check every connected RAM pin; unused address pins 8..10 have no SDF rows.
module ram_timing;
    string expected[0:119];
    string ram;
    integer x, y;

    function automatic string pin_name(input integer i, input bit db);
        string bus;
        integer idx;
        begin
            case (i)
                0: return "RE";
                1: return "RCLKE";
                10: return "WE";
                11: return "WCLKE";
            endcase
            if (i < 10) begin bus = "RADDR"; idx = i - 2; end
            else if (i < 20) begin bus = "WADDR"; idx = i - 12; end
            else if (i < 36) begin bus = "MASK"; idx = i - 20; end
            else if (i < 52) begin bus = "WDATA"; idx = i - 36; end
            else begin bus = "RDATA"; idx = i - 52; end
            if (db) return $sformatf("%s[%0d]", bus, idx);
            return $sformatf("%s_%0d", bus, idx);
        end
    endfunction

    task automatic load_model;
        reg [8191:0] line;
        integer db, i, n, out, t;
        string path, name, kind, src, dst, rise, fall, pin, clk, polarity;
        string setup[0:103], hold[0:103], cq[0:15];
        string lib_pin[0:67];
        real lo, typ, hi;
        begin
            if (!$value$plusargs("table=%s", path)) $fatal(1, "E_RAM_ARC missing table");
            db = $fopen(path, "r");
            if (!db) $fatal(1, "E_RAM_ARC cannot open %s", path);
            for (i = 0; i < 68; i = i + 1) lib_pin[i] = pin_name(i, 1);
            while ($fgets(line, db)) begin
                n = $sscanf(line, "CELL %s", name);
                if (name == "SB_RAM40_4K" && n != 1) begin
                    n = $sscanf(line, "%s %s %s %s %s", kind, src, dst, rise, fall);
                    if (n == 5 && kind == "IOPATH" && src == "posedge:RCLK" && rise == fall) begin
                        for (i = 52; i < 68; i = i + 1)
                            if (dst == lib_pin[i]) cq[i - 52] = rise;
                    end
                    if (n == 4) begin
                        for (i = 0; i < 52; i = i + 1) begin
                            clk = i < 10 ? "posedge:RCLK" : "posedge:WCLK";
                            if (dst == clk) begin
                                if (src == {"posedge:", lib_pin[i]}) t = 2 * i;
                                else if (src == {"negedge:", lib_pin[i]}) t = 2 * i + 1;
                                else t = -1;
                                if (t != -1 && kind == "SETUP") setup[t] = rise;
                                if (t != -1 && kind == "HOLD") hold[t] = rise;
                            end
                        end
                    end
                end
            end
            $fclose(db);

            out = $fopen("arcs.csv", "w");
            if (!out) $fatal(1, "E_RAM_ARC cannot write arcs.csv");
            $fdisplay(out, "pin,edge,clock,sdf_setup_ps,sdf_hold_ps,sdf_cq_ps,table_setup_ps,table_hold_ps,table_cq_ps");
            for (i = 0; i < 104; i = i + 1) begin
                pin = pin_name(i / 2, 0);
                clk = i < 20 ? "RCLK" : "WCLK";
                polarity = i % 2 ? "negedge" : "posedge";
                if (setup[i] == "" || hold[i] == "") $fatal(1, "E_RAM_ARC missing %s %s", polarity, pin);
                // These are tool defaults, not the pin-specific setup and hold requirements.
                expected[i] = $sformatf("(SETUPHOLD (%s %s) (posedge %s) (100:100:100) (0:0:0))", polarity, pin, clk);
                $fdisplay(out, "%s,%s,%s,100,0,,%s,%s,", pin, polarity, clk, setup[i], hold[i]);
            end
            for (i = 0; i < 16; i = i + 1) begin
                rise = cq[i];
                if ($sscanf(rise, "%f:%f:%f", lo, typ, hi) != 3) $fatal(1, "E_RAM_ARC missing RDATA_%0d", i);
                t = $rtoi(hi);
                expected[i+104] = $sformatf("(IOPATH RCLK RDATA_%0d (%0d:%0d:%0d) (%0d:%0d:%0d))", i, t, t, t, t, t, t);
                $fdisplay(out, "RDATA_%0d,posedge,RCLK,,,%0d,,,%s", i, t, cq[i]);
            end
            $fclose(out);
        end
    endtask

    task automatic check_sdf;
        reg [8191:0] line;
        reg [119:0] seen;
        integer f, i, j, n, blocks, labels, units, reads, writes, section;
        string text, kind, a, b, rclk, wclk;
        begin
            f = $fopen("design.sdf", "r");
            if (!f) $fatal(1, "E_RAM_ARC missing SDF");
            blocks = 0; labels = 0; units = 0; reads = 0; writes = 0; seen = 0;
            while ($fgets(line, f)) begin
                text = line;
                i = 0;
                while (text[i] == " ") i = i + 1;
                text = text.substr(i, text.len() - 2);
                if (text == "(TIMESCALE 1ps)") units = units + 1;
                if (text == "(CELL") begin kind = ""; section = 0; end
                if ($sscanf(text, "(CELLTYPE %s", kind) == 1 && kind == "\"ICESTORM_RAM\")") blocks = blocks + 1;
                if (kind == "\"top\")" && $sscanf(text, "(INTERCONNECT %s %s", a, b) == 2) begin
                    if (b == {ram, "/RCLK"}) begin reads = reads + 1; rclk = a; end
                    if (b == {ram, "/WCLK"}) begin writes = writes + 1; wclk = a; end
                end
                if (kind == "\"ICESTORM_RAM\")") begin
                    if (text == {"(INSTANCE ", ram, ")"}) labels = labels + 1;
                    if (text == "(ABSOLUTE") section = 1;
                    if (text == "(TIMINGCHECK") section = 2;
                    if (text == ")") section = 0;
                    if ($sscanf(line, "%s", a) == 1 && (a == "(IOPATH" || a == "(SETUPHOLD")) begin
                        if (section != (a == "(IOPATH" ? 1 : 2))
                            $fatal(1, "E_RAM_ARC wrong SDF section for %s", text);
                        n = -1;
                        for (j = 0; j < 120; j = j + 1)
                            if (expected[j] == text) n = j;
                        if (n < 0 || seen[n]) $fatal(1, "E_RAM_ARC duplicate or wrong %s", text);
                        seen[n] = 1;
                    end
                end
            end
            $fclose(f);
            if (units != 1 || blocks != 1 || labels != 1)
                $fatal(1, "E_RAM_ARC expected one 1ps RAM instance %s (units=%0d blocks=%0d names=%0d)", ram, units, blocks, labels);
            if (reads != 1 || writes != 1 || rclk != wclk || rclk.substr(rclk.len()-21, rclk.len()-1) != "/GLOBAL_BUFFER_OUTPUT")
                $fatal(1, "E_RAM_ARC expected one common global clock");
            for (i = 0; i < 120; i = i + 1)
                if (!seen[i]) $fatal(1, "E_RAM_ARC missing %s", expected[i]);
        end
    endtask

    task automatic check(input reg [4095:0] init_bits);
        reg [8191:0] line;
        reg [255:0] row;
        integer f, i, col, pos, found;
        begin
            f = $fopen("ram.txt", "r");
            if (!f || $fscanf(f, "%s", ram) != 1) $fatal(1, "E_RAM missing placed RAM");
            found = 0;
            while ($fgets(line, f))
                if ($sscanf(line, " (* NEXTPNR_BEL=\"X%d/Y%d/ram\" *)", x, y) == 2) found = found + 1;
            $fclose(f);
            if (found != 1) $fatal(1, "E_RAM missing physical RAM site");

            f = $fopen("decoded.asc", "r");
            if (!f) $fatal(1, "E_RAM missing unpacked bitstream");
            found = 0;
            while ($fgets(line, f)) begin
                if ($sscanf(line, ".ram_data %d %d", col, pos) == 2 && x == col && y == pos) begin
                    found = found + 1;
                    for (i = 0; i < 16; i = i + 1)
                        if ($fscanf(f, "%h", row) != 1 || row !== init_bits[i * 256 +: 256])
                            $fatal(1, "E_RAM bitstream X%0d/Y%0d INIT_%0h", x, y, i);
                end
            end
            $fclose(f);
            if (found != 1) $fatal(1, "E_RAM missing or duplicate bitstream RAM at X%0d/Y%0d", x, y);
            load_model;
            check_sdf;
            $display("{\"status\":\"incomplete\",\"site\":\"X%0d/Y%0d\",\"bitstream_init_bits\":4096,\"setuphold\":104,\"iopath\":16,\"hold_slack\":null,\"io_slack\":null,\"functional_replay\":\"not_run\"}", x, y);
        end
    endtask
endmodule
