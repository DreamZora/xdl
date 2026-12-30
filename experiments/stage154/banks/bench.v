`timescale 1ns/1ps
// Run the mapped circuit with physical probes or the routed one at the package pins.
module bench;
    reg clk, rst, take, load, lane;
    reg [7:0] addr, weight;
    reg [3:0] sample;
    wire [11:0] total;
    wire valid;
    integer f, n, count;
    reg [11:0] old_total, new_total;
    reg old_valid, new_valid;
    correlator dut(.clk(clk),.rst(rst),.take(take),.load(load),.lane(lane),
                   .addr(addr),.weight(weight),.sample(sample),.total(total),.valid(valid));
`ifdef MAPPED
    `include "products.vh"
    wire [10:0] wa = dut.\tap$gen$0.coeff.0.0 .WADDR;
    wire [15:0] wd = dut.\tap$gen$0.coeff.0.0 .WDATA;
    wire [7:0] logical_data = {wd[14],wd[6],wd[10],wd[2],wd[12],wd[4],wd[8],wd[0]};
    wire [1:0] enabled = {dut.\tap$gen$1.coeff.0.0 .WCLKE, dut.\tap$gen$0.coeff.0.0 .WCLKE};
    reg [1:0] expected_en;
    reg [7:0] previous_addr, previous_data;
    reg [7:0] coeff0 [0:255], coeff1 [0:255];
    reg [31:0] expected0, expected1;
    integer writes, products;
`endif

    initial begin
        clk = 0;
        f = $fopen("samples.txt","r");
`ifdef MAPPED
        writes = 0; products = 0;
`endif
        for (n=1;n<=614;n=n+1) begin
            count = $fscanf(f,"%d %d %d %d %d %d %d %d %d %d %d\n",
                rst,take,load,lane,addr,weight,sample,old_total,old_valid,new_total,new_valid);
            if (count!=11) $fatal(1,"sample %0d is incomplete",n);
            #3;
            if (n>1 && {total,valid} !== {old_total,old_valid}) $fatal(1,"pre %0d",n);
`ifdef MAPPED
            if (n>1 && enabled !== expected_en) $fatal(1,"write enables %0d",n);
            if (n>1 && enabled!=0) begin
                if ({wa[6:0],wa[8]} !== previous_addr || logical_data !== previous_data)
                    $fatal(1,"write pins at %0d: %0h/%0h vs %0h/%0h",n,
                           {wa[6:0],wa[8]},logical_data,previous_addr,previous_data);
                writes = writes+1;
            end
            expected_en = rst || !load ? 0 : (lane ? 2 : 1);
            previous_addr = addr;
            previous_data = weight;
            expected0 = coeff0[addr]*sample;
            expected1 = coeff1[addr]*sample;
            if (expected_en==1) coeff0[addr] = weight;
            if (expected_en==2) coeff1[addr] = weight;
`endif
            clk = 1;
            #3;
            if ({total,valid} !== {new_total,new_valid}) $fatal(1,"post %0d: %0h/%b vs %0h/%b",
                n,total,valid,new_total,new_valid);
`ifdef MAPPED
            if (take && !rst) begin
                if (product0 !== expected0 || product1 !== expected1)
                    $fatal(1,"product %0d: %0h/%0h vs %0h/%0h",n,product0,product1,expected0,expected1);
                products = products+2;
            end
`endif
            clk = 0;
            #3;
        end
`ifdef MAPPED
        if (expected_en!=0) $fatal(1,"missing drain");
        $display("writes=%0d products=%0d",writes,products);
`endif
        $display("PASS 614 samples");
        $finish;
    end
endmodule
