// Log observations in address order. The oracle is outside the Verilog model.
module Scan;
    integer address;
    wire active;
    StatusMux dut(.flags(address[3:0]), .index(address[5:4]), .active(active));
    initial begin
        for (address = 0; address < 64; address = address + 1) begin
            #1;
            $display("%b", active);
        end
    end
endmodule
