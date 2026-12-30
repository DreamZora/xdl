// Packed unregistered unsigned multiply. nextpnr scalarizes the operand
// ports and omits pins tied to zero. Only the mapped zero padding can be
// restored here; the selected inputs and parameters are checked separately.
module ICESTORM_DSP #(
  parameter NEG_TRIGGER=0, C_REG=0, A_REG=0, B_REG=0, D_REG=0,
    TOP_8x8_MULT_REG=0, BOT_8x8_MULT_REG=0, PIPELINE_16x16_MULT_REG1=0,
    PIPELINE_16x16_MULT_REG2=0, TOPOUTPUT_SELECT=0, TOPADDSUB_LOWERINPUT=0,
    TOPADDSUB_UPPERINPUT=0, TOPADDSUB_CARRYSELECT=0, BOTOUTPUT_SELECT=0,
    BOTADDSUB_LOWERINPUT=0, BOTADDSUB_UPPERINPUT=0, BOTADDSUB_CARRYSELECT=0,
    MODE_8x8=0, A_SIGNED=0, B_SIGNED=0
) (
  input wire A_0, A_1, A_2, A_3, A_4, A_5, A_6, A_7,
  input wire B_0, B_1, B_2, B_3, B_4, B_5, B_6, B_7,
  output O_0, O_1, O_2, O_3, O_4, O_5, O_6, O_7,
         O_8, O_9, O_10, O_11, O_12, O_13, O_14, O_15,
         O_16, O_17, O_18, O_19, O_20, O_21, O_22, O_23,
         O_24, O_25, O_26, O_27, O_28, O_29, O_30, O_31
);
  initial begin
    if (NEG_TRIGGER || C_REG || A_REG || B_REG || D_REG ||
        TOP_8x8_MULT_REG || BOT_8x8_MULT_REG || PIPELINE_16x16_MULT_REG1 ||
        PIPELINE_16x16_MULT_REG2 || TOPOUTPUT_SELECT != 3 || BOTOUTPUT_SELECT != 3 ||
        TOPADDSUB_LOWERINPUT || TOPADDSUB_UPPERINPUT || TOPADDSUB_CARRYSELECT ||
        BOTADDSUB_LOWERINPUT || BOTADDSUB_UPPERINPUT || BOTADDSUB_CARRYSELECT ||
        MODE_8x8 || A_SIGNED || B_SIGNED) $fatal(1, "unsupported packed multiply mode");
  end
  SB_MAC16 #(.TOPOUTPUT_SELECT(2'b11), .BOTOUTPUT_SELECT(2'b11)) hard (
    .A({8'd0,A_7,A_6,A_5,A_4,A_3,A_2,A_1,A_0}),
    .B({8'd0,B_7,B_6,B_5,B_4,B_3,B_2,B_1,B_0}),
    .O({O_31,O_30,O_29,O_28,O_27,O_26,O_25,O_24,
        O_23,O_22,O_21,O_20,O_19,O_18,O_17,O_16,
        O_15,O_14,O_13,O_12,O_11,O_10,O_9,O_8,
        O_7,O_6,O_5,O_4,O_3,O_2,O_1,O_0})
  );
endmodule
