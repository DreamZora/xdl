module cpu_bench #(parameter WORDS = 1, CYCLES = 1);
    reg clk = 0, rst, allow;
    reg [31:0] rom [0:WORDS-1];
    reg calendar [0:CYCLES-1];
    reg [31:0] ram, rdata;
    reg rsp_valid, rsp_error;
    wire req_valid, fetch, write_en, rsp_ready, retire, rd_we;
    wire [31:0] addr, wdata, pc, insn, next_pc, rd_data, mem_addr, mem_data;
    wire [1:0] size_code;
    wire [3:0] strb, rmask, wmask;
    wire [4:0] rd;
    wire [2:0] fault;

    wire ack, err, irq;
    wire [7:0] read_byte;
    wire result_access = addr == 32'h100;
    wire req = req_valid && !fetch && !result_access;
    wire req_ready = req_valid && (fetch || result_access || ack);

    Core32 core(.*);
    // Icarus 12 coerces some input var logic ports connected to wires to
    // inout. Drive the same four pins through combinational variables.
    logic req_pin, wr_pin;
    logic [7:0] addr_pin, wd_pin;
    always @* begin
        req_pin = req;
        wr_pin = write_en;
        addr_pin = addr[7:0];
        wd_pin = wdata[7:0];
    end
    Trial device(.clk(clk), .rst(rst), .req(req_pin), .wr(wr_pin), .addr(addr_pin),
                 .wd(wd_pin), .allow(allow), .ack(ack), .err(err),
                 .rd(read_byte), .irq(irq));

    // Only real transfers can update memory or provide an answer to the CPU.
    always @(posedge clk) begin
        rsp_valid <= 0;
        rsp_error <= 0;
        rdata <= 0;
        if (rst)
            ram <= 32'hdeadbeef;
        else if (req_valid && req_ready) begin
            rsp_valid <= 1;
            if (fetch)
                rdata <= rom[(addr - 32'h80000000) >> 2];
            else if (result_access) begin
                if (write_en)
                    ram <= wdata;
                else
                    rdata <= ram;
            end else begin
                rsp_error <= err;
                rdata <= {24'b0, read_byte};
            end
        end
    end

    integer cycle;
    task observe(input bit after_edge);
        $display("pins %0d %0d %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h %h",
                 cycle, after_edge, req_valid, fetch, addr, write_en, size_code, strb,
                 wdata, rsp_ready, retire, pc, insn, next_pc, rd_we, rd, rd_data,
                 mem_addr, rmask, wmask, mem_data, fault, rsp_valid, rsp_error, rdata,
                 req_ready, ack, err, read_byte, irq, ram);
    endtask

    initial begin
        $readmemh("rom.hex", rom);
        $readmemb("allow.bin", calendar);
        for (cycle = 0; cycle < CYCLES; cycle = cycle + 1) begin
            rst = cycle == 0;
            allow = calendar[cycle];
            #1;
            if (!rst) observe(0);
            clk = 1;
            #1;
            observe(1);
            clk = 0;
            #1;
        end
        $finish;
    end
endmodule
