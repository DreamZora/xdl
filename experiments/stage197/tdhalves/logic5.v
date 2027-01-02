module truth_probe(input a, b, c, d, e, output y);
    wire [31:0] lookup = `FUNCTION;
    assign y = lookup[{e,d,c,b,a}];
endmodule
