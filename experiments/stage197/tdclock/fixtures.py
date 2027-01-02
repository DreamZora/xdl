"""Two co-located state bits sharing the clock, enable and reset."""
TRAIN = (0, 1, 2, 4, 8, 16, 32)
TEST = (0, 63, 41, 22, 64)


def fixture(site):
    return ("set_pin_assignment {clk} {LOCATION=P34; IOSTANDARD=LVCMOS33;}\n"
            "set_pin_assignment {yn} {LOCATION=P11; IOSTANDARD=LVCMOS33;}\n"
            "set_inst_assignment {element} {location = "+site+";}\n")


def source(z, mask):
    cell = "EG_PHY_MSLICE" if z < 2 else "EG_PHY_LSLICE"
    extra = "" if z < 2 else ".e(2'b00),"
    ram = [f".dpram_{key}({value if z < 2 else ''})" for key, value in (
        ("mode","1'b0"), ("di","2'b00"), ("waddr","4'b0000"), ("wclk","1'b0"), ("we","1'b0"))]
    return f"""module truth_probe(input a,b,c,d,clk,output y,yn);
    wire global_clk;
    EG_LOGIC_BUFG spine (.i(clk), .o(global_clk));
    {cell} #(
        .MODE("LOGIC"), .DFFMODE("FF"), .REG0_SD("MI"), .REG1_SD("MI"),
        .CLKMUX("{'INV' if mask & 1 else 'CLK'}"),
        .SRMODE("{'ASYNC' if mask & 2 else 'SYNC'}"),
        .SRMUX("{'INV' if mask & 4 else 'SR'}"),
        .CEMUX("{'INV' if mask & 8 else 'CE'}"),
        .REG0_REGSET("{'SET' if mask & 16 else 'RESET'}"),
        .REG1_REGSET("{'SET' if mask & 32 else 'RESET'}")
    ) element (
        .a(2'b00), .b(2'b00), .c(2'b00), .d(2'b00), {extra}
        .mi({{b,a}}), .q({{yn,y}}), .ce(c), .sr(d), .clk(global_clk),
        .fci(1'b0), .f(), .fx(), .fco(), {", ".join(ram)}
    );
endmodule
"""


INFER = (0, 1, 2, 3, 28, 29, 30, 31, 63)


def ordinary(mask):
    edge = "negedge" if mask & 1 else "posedge"
    reset = "negedge" if mask & 4 else "posedge"
    release = f" or {reset} d" if mask & 2 else ""
    return f"""module truth_probe(input a,b,c,d,clk,output y,yn);
    wire global_clk;
    EG_LOGIC_BUFG spine (.i(clk), .o(global_clk));
    reg [1:0] value;
    always @({edge} global_clk{release}) begin
        if ({"!" if mask & 4 else ""}d) value <= 2'd{mask >> 4};
        else if ({"!" if mask & 8 else ""}c) value <= {{b,a}};
    end
    assign {{yn,y}}=value;
endmodule
"""
