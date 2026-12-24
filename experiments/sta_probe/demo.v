module demo(input x, output fast, output slow);
  BUF2NS a(.A(x), .Y(fast));
  BUF2NS b(.A(fast), .Y(slow));
endmodule
