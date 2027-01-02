`timescale 1ns/1ps
`include "pins.vh"

// Independently sample one memory word at the package boundary. The reference
// never reads the DUT's state or uses a controller-generated clock as a timer.
module tb;
    reg clk = 0, rst = 1, valid = 0, wr = 0;
    reg [22:0] addr = 0;
    reg [31:0] wdata = 0;
    reg [3:0] enable = 0;
    wire ready, done, error, ck, ck_n, cs_n, reset_n, dq_oe, rwds_oe;
    wire [31:0] rdata;
    tri [15:0] dq;
    tri [1:0] rwds;
    reg [15:0] mem_data = 16'hzzzz;
    reg [1:0] mem_strobe = 2'bzz;
    reg [31:0] stored;

    assign dq = mem_data;
    assign rwds = mem_strobe;
    harness dut(.*);

    // An external high-Z requirement is distinct from simply observing the
    // desired data. Even equal drivers during a read must be rejected.
    task automatic check_outputs(input bit clock_level, selected, drives_dq, drives_rwds);
        begin
            if (ck_n !== ~ck) $fatal(1, "CK# complement");
            if (ck !== clock_level) $fatal(1, "CK edge");
            if (cs_n !== !selected) $fatal(1, "CS# frame");
            if (reset_n !== !rst) $fatal(1, "RESET#");
            if (rwds_oe !== drives_rwds) $fatal(1, "RWDS owner");
            if (dq_oe !== drives_dq) $fatal(1, "DQ owner");
            if (!drives_rwds && rwds !== mem_strobe) $fatal(1, "RWDS owner");
            if (!drives_dq && dq !== mem_data) $fatal(1, "DQ content");
        end
    endtask

    task automatic idle_cycle;
        begin
            #5 clk = 1;
            #2 check_outputs(0, 0, 0, 0);
            if (ready !== 0 || done !== 0 || error !== 0) $fatal(1, "idle response");
            #3 clk = 0;
        end
    endtask

    task automatic transfer(input bit writing, input [31:0] data, input [3:0] lanes);
        integer n, octet, offset;
        reg [47:0] command;
        reg [15:0] half_word;
        reg [1:0] masked;
        begin
            if (ready !== 1) $fatal(1, "request not accepted");
            valid = 1;
            wr = writing;
            addr = 23'h71ad35;
            wdata = data;
            enable = lanes;
            command = writing ? 48'h200e35a60005 : 48'ha00e35a60005;
            for (n = 1; n <= 74; n = n + 1) begin
                #5 clk = 1;
                // Slave drives the latency indication, then releases for a
                // write. Reads launch data at CK edges, before capture.
                #1;
                if (n == 1) mem_strobe = 2'b11;
                if (n == 13) mem_strobe = writing ? 2'bzz : 2'b00;
                if (!writing && n == 66) begin
                    mem_data = stored[31:16];
                    mem_strobe = 2'b11;
                end
                if (!writing && n == 68) begin
                    mem_data = stored[15:0];
                    mem_strobe = 2'b00;
                end
                if (n == 70) begin
                    mem_data = 16'hzzzz;
                    mem_strobe = 2'bzz;
                end
                #1;
                check_outputs(n < 70 && n % 4 >= 2, n < 70,
                              n <= 12 || (writing && n >= 65 && n <= 68),
                              writing && n >= 61 && n <= 68);
                if (n <= 12) begin
                    octet = (n-1)/2;
                    if (dq !== {8'h00, command[47-8*octet -: 8]})
                        $fatal(1, "CA byte %0d: got %h", octet+1, dq);
                end
                if (writing && n >= 61 && n <= 64 && rwds !== 0)
                    $fatal(1, "RWDS preamble");
                if (writing && n >= 65 && n <= 68) begin
                    offset = n <= 66 ? 16 : 0;
                    masked = n <= 66 ? ~lanes[3:2] : ~lanes[1:0];
                    half_word = data[offset +: 16];
                    if (rwds !== masked) $fatal(1, "RWDS byte mask: n=%0d", n);
                    if (dq !== half_word) $fatal(1, "write payload: n=%0d", n);
                    if (n == 66 || n == 68) begin
                        if (!rwds[0]) stored[offset +: 8] = dq[7:0];
                        if (!rwds[1]) stored[offset+8 +: 8] = dq[15:8];
                    end
                end
                if (error !== 0 || done !== (n == 70)) $fatal(1, "completion: n=%0d", n);
                if (ready !== (n == 74)) $fatal(1, "request spacing: n=%0d", n);
                if (!writing && n == 70 && rdata !== data)
                    $fatal(1, "read payload: want %h got %h", data, rdata);
                #3 clk = 0;
                // Change all unaccepted request inputs after the handshake.
                valid = 0;
                wr = !writing;
                addr = 0;
                wdata = 0;
                enable = 0;
            end
        end
    endtask

    task automatic boot(input [1:0] indication);
        integer n, octet;
        reg [63:0] cr1;
        begin
            // Readiness cannot substitute for the memory recovery interval.
            rst = 1;
            valid = 1;
            repeat (21) idle_cycle();
            rst = 0;
            repeat (15000) idle_cycle();
            cr1 = 64'h600001000001ff81;
            for (n = 1; n <= 22; n = n + 1) begin
                #5 clk = 1;
                #1;
                if (n == 1) mem_strobe = indication;
                if (n == 13) mem_strobe = 2'b00;
                if (n == 17) mem_strobe = 2'bzz;
                #1;
                check_outputs(n <= 16 && n % 4 >= 2, n <= 17, n <= 16, 0);
                if (n <= 16) begin
                    octet = (n-1)/2;
                    if (dq !== {8'h00, cr1[63-8*octet -: 8]})
                        $fatal(1, "CR1 byte %0d: got %h", octet+1, dq);
                end
                if (done !== 0 || error !== 0 || ready !== (n == 22))
                    $fatal(1, "startup handshake: n=%0d", n);
                #3 clk = 0;
            end
            valid = 0;
        end
    endtask

    initial begin
        boot(2'b11);
        boot(2'b00);
        transfer(1, 32'hdeadbeef, 4'hf);
        transfer(0, 32'hdeadbeef, 4'h0);
        transfer(1, 32'h5ac38124, 4'h9);
        transfer(0, 32'h5aadbe24, 4'h0);
        $display("PASS hyperbus differential + 4 transfers");
        $finish(0);
    end
endmodule
