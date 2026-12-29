`timescale 1ns/1ps
module tb;
    reg clk, rst;
    reg [7:0] switches;
    wire request, instruction, store, response, retire, select_io, enable_io;
    wire [31:0] addr, payload;
    wire [3:0] lanes;
    wire [2:0] status;
    wire [7:0] leds;

`ifdef SOCKET
    Chip dut(.pins_in({switches,rst,clk}), .pins_out({leds,status,payload,lanes,
              addr,enable_io,select_io,retire,response,store,instruction,request}));
`else
    Board dut(.clk(clk), .rst(rst), .switches(switches), .request(request),
              .instruction(instruction), .store(store), .response(response),
              .retire(retire), .select_io(select_io), .enable_io(enable_io),
              .addr(addr), .lanes(lanes), .payload(payload), .status(status), .leds(leds));
`endif

    integer file, sample;
    task observe;
        input [7:0] phase;
        begin
            $display("%0d %c %h %h %h %h %h %h %h %h %h %h %h %h", sample, phase,
                     request, instruction, store, response, retire, select_io, enable_io,
                     addr, lanes, payload, status, leds);
        end
    endtask
    initial begin
        file = $fopen("stimulus.txt", "r");
        if (!file) $finish;
        #2 clk = 0;
        for (sample=1; !$feof(file); sample=sample+1) begin
            if ($fscanf(file, "%d %d\n", rst, switches) != 2) $finish;
            #10;
            if (sample > 1) observe("P");
            #10 clk = 1;
            #10 observe("S");
            #10 clk = 0;
        end
        $display("END %0d", sample-1);
        $fclose(file);
    end
endmodule
