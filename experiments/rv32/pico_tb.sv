`timescale 1ns/1ps
`default_nettype none

module pico_tb;
    localparam [31:0] BASE = 32'h80000000;
    reg clk = 0, resetn = 0;
    always #5 clk = !clk;
    reg [31:0] ram [0:1023];
    integer cycle = 0;
    integer wait_cycles;
    wire valid, instr, trap;
    wire [31:0] addr, wdata;
    wire [3:0] strb;
    wire ready = cycle % (wait_cycles + 1) == 0;
    wire [31:0] rdata = ram[addr[11:2]];
    wire retired, exception, interrupt;
    wire [63:0] order;
    wire [31:0] insn, pc, next_pc, rd_data, mem_addr, mem_read, mem_write;
    wire [4:0] rd;
    wire [3:0] rmask, wmask;

    picorv32 #(
        .PROGADDR_RESET(BASE),
        .ENABLE_COUNTERS(0), .ENABLE_COUNTERS64(0),
        .ENABLE_REGS_16_31(1), .CATCH_MISALIGN(1), .CATCH_ILLINSN(1),
        .COMPRESSED_ISA(0), .ENABLE_IRQ(0), .ENABLE_PCPI(0),
        .ENABLE_MUL(0), .ENABLE_FAST_MUL(0), .ENABLE_DIV(0)
    ) cpu (
        .clk(clk), .resetn(resetn), .trap(trap), .irq(32'b0),
        .pcpi_wr(1'b0), .pcpi_rd(32'b0), .pcpi_wait(1'b0), .pcpi_ready(1'b0),
        .mem_valid(valid), .mem_instr(instr), .mem_ready(ready),
        .mem_addr(addr), .mem_rdata(rdata), .mem_wdata(wdata), .mem_wstrb(strb),
        .rvfi_valid(retired), .rvfi_order(order), .rvfi_insn(insn),
        .rvfi_pc_rdata(pc), .rvfi_pc_wdata(next_pc),
        .rvfi_rd_addr(rd), .rvfi_rd_wdata(rd_data),
        .rvfi_trap(exception), .rvfi_intr(interrupt),
        .rvfi_mem_addr(mem_addr), .rvfi_mem_rmask(rmask), .rvfi_mem_wmask(wmask),
        .rvfi_mem_rdata(mem_read), .rvfi_mem_wdata(mem_write)
    );

    initial begin
        if (!$value$plusargs("wait=%d", wait_cycles)) $fatal(1, "missing +wait");
        $readmemh("initial.hex", ram);
        repeat (4) @(negedge clk);
        resetn = 1;
    end

    always @(posedge clk) if (resetn) begin
        cycle <= cycle + 1;
        if (cycle >= 512) $fatal(1, "timeout");
        if (valid && ready) begin
            if (instr === 1'bx || instr === 1'bz) $fatal(1, "unknown mem_instr");
            if (addr[31:12] !== BASE[31:12] || addr[1:0] !== 0 || ^addr === 1'bx)
                $fatal(1, "out-of-range or misaligned address %h", addr);
            if (strb === 4'hf && !instr)
                ram[addr[11:2]] <= wdata;
            else if (strb !== 4'h0)
                $fatal(1, "unexpected byte mask %h", strb);
            if (!instr)
                $display("BUS %h %h %h", addr, strb, strb ? wdata : rdata);
        end
    end

    // RVFI and memory are stable after the rising edge.
    always @(negedge clk) if (resetn) begin
        if (trap) $fatal(1, "unexpected trap");
        if (retired) begin
            if (exception !== 0 || interrupt !== 0) $fatal(1, "unexpected event");
            $display("RET %h %h %h %h %h %h %h %h %h %h", order, pc, insn, next_pc,
                rd, rd ? rd_data : 0, rmask, wmask, rmask || wmask ? mem_addr : 0,
                rmask ? mem_read : wmask ? mem_write : 0);
            if (next_pc == BASE + 40) begin
                $writememh("final.hex", ram);
                $display("STOP %d", cycle);
                $finish;
            end
        end
    end
endmodule

`default_nettype wire
