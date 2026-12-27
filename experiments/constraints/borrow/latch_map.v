(* techmap_celltype = "$dlatch" *)
module level(input D, EN, output Q);
    parameter WIDTH = 1;
    parameter EN_POLARITY = 1;
    wire _TECHMAP_FAIL_ = WIDTH != 1;
    if (EN_POLARITY)
        sg13g2_dlhq_1 _TECHMAP_REPLACE_ (.GATE(EN), .D(D), .Q(Q));
    else
        sg13g2_dllrq_1 _TECHMAP_REPLACE_ (.GATE_N(EN), .RESET_B(1'b1), .D(D), .Q(Q));
endmodule
