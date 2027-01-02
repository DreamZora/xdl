module hyperbus(  // xumi:hyperbus.xum:3:8
    input wire clk,  // xumi:4:8
    input wire rst,  // xumi:4:37
    input wire valid,  // xumi:5:8
    input wire wr,  // xumi:5:23
    input wire [22:0] addr,  // xumi:5:35
    input wire [31:0] wdata,  // xumi:5:54
    input wire [3:0] enable,  // xumi:5:74
    input wire [15:0] dq_i,  // xumi:6:8
    input wire [1:0] rwds_i,  // xumi:6:27
    output wire ready,  // xumi:7:9
    output wire done,  // xumi:7:25
    output wire error,  // xumi:7:40
    output wire [31:0] rdata,  // xumi:7:56
    output wire ck,  // xumi:8:9
    output wire ck_n,  // xumi:8:22
    output wire cs_n,  // xumi:8:37
    output wire reset_n,  // xumi:8:52
    output wire dq_oe,  // xumi:9:9
    output wire [15:0] dq_o,  // xumi:9:25
    output wire rwds_oe,  // xumi:9:45
    output wire [1:0] rwds_o  // xumi:9:63
);
    reg active;  // xumi:18:13
    reg [13:0] recovery;  // xumi:19:13
    reg configured;  // xumi:20:13
    reg [6:0] phase;  // xumi:21:13
    reg writing;  // xumi:22:13
    reg [22:0] address;  // xumi:23:13
    reg [31:0] payload;  // xumi:24:13
    reg [3:0] mask;  // xumi:25:13
    reg ca_failed;  // xumi:26:13
    reg bad;  // xumi:27:13
    reg [15:0] first;  // xumi:28:13
    reg [31:0] received;  // xumi:29:13
    wire idle;  // xumi:31:13
    wire start_config;  // xumi:32:13
    wire end_config;  // xumi:33:13
    wire launch;  // xumi:34:13
    wire sending;  // xumi:35:13
    wire finish;  // xumi:36:13
    wire sample_a;  // xumi:37:13
    wire sample_b;  // xumi:38:13
    wire invalid_ca;  // xumi:40:13
    wire invalid;  // xumi:41:13
    wire [7:0] flags;  // xumi:57:13
    wire [3:0] pad4;  // xumi:58:13
    wire [4:0] pad5;  // xumi:59:13
    wire [7:0] pad8;  // xumi:60:13
    wire [7:0] command;  // xumi:61:13
    wire [7:0] config_byte;  // xumi:65:13
    wire config_drive;  // xumi:67:13
    wire memory_active;  // xumi:68:13
    wire selected;  // xumi:69:13
    wire level;  // xumi:70:13
    wire data_phase;  // xumi:71:13
    wire preamble;  // xumi:72:13
    wire front;  // xumi:73:13
    wire [15:0] word;  // xumi:74:13
    wire [1:0] strobes;  // xumi:75:13
    wire [13:0] recovery$sub = (recovery - 14'd1);  // xumi:43:56
    wire [6:0] phase$add = (phase + 7'd1);  // xumi:46:80
    wire [3:0] command$slice = (address >> 19);  // xumi:61:67
    wire [7:0] command$slice$2 = (address >> 11);  // xumi:62:36
    wire [7:0] command$slice$3 = (address >> 3);  // xumi:62:74
    wire [2:0] command$slice$4 = (address >> 0);  // xumi:63:54
    wire level$bit = (phase >> 1);  // xumi:70:32
    wire [15:0] word$slice = (payload >> 16);  // xumi:74:28
    wire [15:0] word$slice$2 = (payload >> 0);  // xumi:74:53
    wire [1:0] strobes$slice = (mask >> 2);  // xumi:75:31
    wire [1:0] strobes$slice$2 = (mask >> 0);  // xumi:75:51
    assign idle = (phase == 7'd0);  // xumi:31:26
    assign start_config = (((!configured) & idle) & (recovery == 14'd0));  // xumi:32:47
    assign end_config = ((!configured) & (phase == 7'd21));  // xumi:33:38
    assign launch = ((configured & idle) & valid);  // xumi:34:40
    assign sending = ((!idle) & (phase <= 7'd12));  // xumi:35:29
    assign finish = (phase == 7'd70);  // xumi:36:28
    assign sample_a = ((!writing) & (phase == 7'd66));  // xumi:37:33
    assign sample_b = ((!writing) & (phase == 7'd68));  // xumi:38:33
    assign invalid_ca = ((configured & (phase == 7'd8)) & (rwds_i != 2'd3));  // xumi:40:52
    assign invalid = ((invalid_ca | (sample_a & (rwds_i != 2'd3))) | (sample_b & (rwds_i != 2'd0)));  // xumi:41:63
    assign flags = (writing ? 8'd32 : 8'd160);  // xumi:57:38
    assign pad4 = 4'd0;  // xumi:58:29
    assign pad5 = 5'd0;  // xumi:59:29
    assign pad8 = 8'd0;  // xumi:60:29
    assign command = ((phase <= 7'd2) ? flags : ((phase <= 7'd4) ? {pad4, command$slice} : ((phase <= 7'd6) ? command$slice$2 : ((phase <= 7'd8) ? command$slice$3 : ((phase <= 7'd10) ? pad8 : {pad5, command$slice$4})))));  // xumi:61:34
    assign config_byte = ((phase <= 7'd2) ? 8'd96 : ((phase <= 7'd4) ? 8'd0 : ((phase <= 7'd6) ? 8'd1 : ((phase <= 7'd10) ? 8'd0 : ((phase <= 7'd12) ? 8'd1 : ((phase <= 7'd14) ? 8'd255 : 8'd129))))));  // xumi:65:47
    assign config_drive = (((!configured) & (!idle)) & (phase <= 7'd16));  // xumi:67:48
    assign memory_active = ((phase < 7'd70) & ((!ca_failed) | (phase <= 7'd13)));  // xumi:68:48
    assign selected = ((!idle) & (configured ? memory_active : (phase <= 7'd17)));  // xumi:69:30
    assign level = (selected & level$bit);  // xumi:70:30
    assign data_phase = (((writing & (!bad)) & (phase >= 7'd65)) & (phase < 7'd69));  // xumi:71:65
    assign preamble = (((writing & (!bad)) & (phase >= 7'd61)) & (phase < 7'd65));  // xumi:72:67
    assign front = (phase < 7'd67);  // xumi:73:27
    assign word = (front ? word$slice : word$slice$2);  // xumi:74:26
    assign strobes = (front ? strobes$slice : strobes$slice$2);  // xumi:75:29
    assign ready = (configured & idle);  // xumi:77:34
    assign done = finish;  // xumi:78:22
    assign error = (finish & bad);  // xumi:79:30
    assign rdata = (((finish & (!writing)) & (!bad)) ? received : 32'd0);  // xumi:80:50
    assign ck = level;  // xumi:81:20
    assign ck_n = (!level);  // xumi:82:22
    assign cs_n = (!selected);  // xumi:83:22
    assign reset_n = active;  // xumi:84:25
    assign dq_oe = ((config_drive | sending) | data_phase);  // xumi:85:46
    assign dq_o = (config_drive ? {pad8, config_byte} : (sending ? {pad8, command} : (data_phase ? word : 16'd0)));  // xumi:86:35
    assign rwds_oe = (data_phase | preamble);  // xumi:88:36
    assign rwds_o = (data_phase ? strobes : 2'd0);  // xumi:89:35
    always @(posedge clk) begin  // xumi:17:10
        if (rst) begin
            active <= 1'd0;  // xumi:18:27
            recovery <= 14'd15000;  // xumi:19:51
            configured <= 1'd0;  // xumi:20:31
            phase <= 7'd0;  // xumi:21:30
            writing <= 1'd0;  // xumi:22:28
            address <= 23'd0;  // xumi:23:33
            payload <= 32'd0;  // xumi:24:33
            mask <= 4'd0;  // xumi:25:29
            ca_failed <= 1'd0;  // xumi:26:30
            bad <= 1'd0;  // xumi:27:24
            first <= 16'd0;  // xumi:28:31
            received <= 32'd0;  // xumi:29:34
        end else begin
            active <= 1'd1;  // xumi:42:23
            recovery <= ((recovery == 14'd0) ? 14'd0 : recovery$sub);  // xumi:43:41
            configured <= (configured | end_config);  // xumi:44:38
            phase <= ((launch | start_config) ? 7'd1 : (((idle | end_config) | (phase == 7'd73)) ? 7'd0 : phase$add));  // xumi:45:46
            writing <= (launch ? wr : writing);  // xumi:47:31
            address <= (launch ? addr : address);  // xumi:48:31
            payload <= (launch ? wdata : payload);  // xumi:49:31
            mask <= (launch ? (enable ^ 4'd15) : mask);  // xumi:50:28
            ca_failed <= (launch ? 1'd0 : (ca_failed | invalid_ca));  // xumi:51:33
            bad <= (launch ? 1'd0 : (bad | invalid));  // xumi:52:27
            first <= (sample_a ? dq_i : first);  // xumi:53:31
            received <= (sample_b ? {first, dq_i} : received);  // xumi:54:34
        end
    end
endmodule
