`timescale 1ns/1ps
module bench;
    reg sys_clk, io_clk, rx_clk, rst_n, reset_rx;
    wire uart_tx, gpio_o, gpio_oe, wd_reset, done, fault;
    wire gpio_i = gpio_o & gpio_oe;
    station dut (
        .sys_clk(sys_clk), .io_clk(io_clk), .rst_n(rst_n), .gpio_i(gpio_i),
        .uart_tx(uart_tx), .gpio_o(gpio_o), .gpio_oe(gpio_oe),
        .wd_reset(wd_reset), .done(done), .fault(fault)
    );

    wire [7:0] data;
    wire valid, busy, overrun, frame_error;
    reg [1:0] held;
    wire ready = held == 2;
    uart_rx #(.DATA_WIDTH(8)) receiver (
        .clk(rx_clk), .rst(reset_rx), .rxd(uart_tx), .prescale(16'd3),
        .m_axis_tdata(data), .m_axis_tvalid(valid), .m_axis_tready(ready),
        .busy(busy), .overrun_error(overrun), .frame_error(frame_error)
    );
`ifdef WITH_MONITOR
    monitor observer (.clk(rx_clk), .rst(reset_rx), .data(data), .fire(valid && ready));
`endif

    integer step;
    always @(posedge rx_clk) begin
        if (reset_rx)
            held <= 0;
        else begin
            // Sample the actual stream handshake before the receiver updates.
            $display("RX %0d %b", step, {overrun, frame_error, busy, valid, ready, data});
            held <= valid && !ready ? held + 1 : 0;
        end
    end

    initial begin
        {sys_clk, io_clk, rx_clk, rst_n, reset_rx} = 5'b00011;
        #20; rst_n = 0;
        #1; $display("P %b", {uart_tx, gpio_o, gpio_oe, wd_reset, done, fault});
        #39; rst_n = 1;
        for (step = 1; step <= 24000; step = step + 1) begin
            #19;
            // Independent free-running receiver clock, even when the transmitter stops.
            {sys_clk, io_clk, rx_clk} = {
                step[0],
                (step >= 5500 && step < 15000) ? 1'b0 : step[1] ^ step[0],
                step[1] ^ step[0]
            };
            #1; reset_rx = 0;
            $display("P %b", {uart_tx, gpio_o, gpio_oe, wd_reset, done, fault});
        end
        $display("PASS");
    end
endmodule
