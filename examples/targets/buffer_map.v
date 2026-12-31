// Preserve the two named instances for path analysis, even though y == data.
module Buffer(input data, output y);
    BUF _TECHMAP_REPLACE_ (.A(data), .Y(y));
endmodule
