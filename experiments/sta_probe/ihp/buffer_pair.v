module buffer_pair(input x, output y);
  wire mid;
  sg13g2_buf_1 first(.A(x), .X(mid));
  sg13g2_buf_1 second(.A(mid), .X(y));
endmodule
