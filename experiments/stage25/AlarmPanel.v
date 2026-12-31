module Reference(input clk, rst, input [3:0] power, ack_power, thermal, ack_thermal,
                 output reg [3:0] power_pending, thermal_pending);
    always @(posedge clk) begin
        power_pending <= rst ? 0 : power | (power_pending & ~ack_power);
        thermal_pending <= rst ? 0 : thermal | (thermal_pending & ~ack_thermal);
    end
endmodule

module Monitor(input clk, rst, input [3:0] power, ack_power, thermal, ack_thermal,
               input [3:0] power_pending, thermal_pending, output reg xumi_trigger, output xumi_ok);
    reg [3:0] previous_power, must_clear;
    always @(posedge clk) begin
        xumi_trigger <= !rst && |(power_pending & ack_power);
        must_clear <= power_pending & ack_power;
        previous_power <= power;
    end
    assign xumi_ok = (power_pending & must_clear) == (previous_power & must_clear);
endmodule
