# tiny-tpu 上游预检

为[加速器计划](npu-plan.md)复核一组可判错的输入。固定 [tinycomputers/tiny-tpu 的四个 RTL 模块](https://github.com/tinycomputers/tiny-tpu/tree/910063ac2019e1ac8646d64ad176afd2c22a5d91/rtl)，不改上游。矩阵 A 为负单位阵，B 按行填入 1 到 16，故结果逐项等于 −B。用上升沿采样 `start`，在随后下降沿读取稳定输出。第 0 拍额外观察第一路权重从控制器到顶层的连接。

| 仿真器 | 第 0 拍控制器输出 / 顶层接收 | +14 拍 `done` / `C[3][3]` | +15 拍 `done` / `C[3][3]` | 数值核对 |
| --- | --- | --- | --- | --- |
| Verilator 5.032 | 1 / 1 | 1 / 0 | 0 / −16 | 16/16 通过 |
| Icarus 12.0 | 1 / x | 1 / 0 | 0 / x | 首项 `C[0][0]` 为 x，期望 −1，退出码 1 |

这是一次上游 RTL 对照。当时只跑了单例。后续 [N0](../experiments/tiny_tpu/README.md) 已补跑上游套件和独立模型，Xumi 复刻与 NVDLA 尚未执行。Verilator 的结果不能排除四态仿真的未知值传播问题。Icarus 的结果也不能单独判定上游算术有错。

## 复现一组顶层输入

在独立目录取上述修订，工作树保持干净。将以下测试台保存到仓库外的临时目录，文件名为 `check.sv`。

```systemverilog
module preflight;
  logic clk = 0, rst_n = 1, start = 0;
  logic signed [7:0] a[4][4], b[4][4];
  wire signed [31:0] c[4][4];
  wire done;
  tiny_tpu_top dut(.clk(clk), .rst_n(rst_n), .start(start),
    .a_in(a), .b_in(b), .c_buf(c), .done(done),
    .dbg_fsm_state(), .dbg_weight(), .dbg_act(), .dbg_psum(), .dbg_west(), .dbg_south());
  always #5 clk = !clk;
  initial begin
    for (int i=0; i<4; i++) for (int j=0; j<4; j++) begin
      a[i][j] = i == j ? -8'sd1 : 8'sd0;
      b[i][j] = 8'(i*4+j+1);
    end
    #1 rst_n = 0;
    repeat (2) @(negedge clk);
    rst_n = 1;
    start = 1;
    for (int t=0; t<=15; t++) begin
      @(negedge clk);
      start = 0;
      if (t == 0) $display("weight[0] ctrl=%d top=%d", dut.u_ctrl.weight_col[0], dut.weight_col[0]);
      if (t >= 14) $display("t=%d done=%b c33=%d", t, done, c[3][3]);
      if (done !== (t == 14)) $fatal(1, "done at %d", t);
      if (t == 14 && c[3][3] !== 0) $fatal(1, "early result");
    end
    for (int i=0; i<4; i++) for (int j=0; j<4; j++)
      if (c[i][j] !== -(i*4+j+1)) $fatal(1, "C[%d][%d]=%d", i, j, c[i][j]);
    $display("16/16 passed");
    $finish;
  end
endmodule
```

在该临时目录运行以下命令，`TINY_TPU` 指向上游仓库。两个仿真器分别执行，Icarus 的失败应保留。

```sh
test "$(git -C "$TINY_TPU" rev-parse HEAD)" = 910063ac2019e1ac8646d64ad176afd2c22a5d91 || exit 1
rtl="$TINY_TPU/rtl"
set -- "$rtl/pe.sv" "$rtl/systolic_array.sv" "$rtl/controller.sv" "$rtl/tiny_tpu_top.sv" check.sv
verilator --binary --timing --top-module preflight --Mdir replay "$@" && ./replay/Vpreflight
iverilog -g2012 -s preflight -o civ "$@" && vvp civ
```

## 缩小到一个数组端口

在同一 Icarus 版本下独立运行 `iverilog -g2012 -s Port -o port port.sv && vvp port`。两个实例分别接到父模块的 `logic` 和 `wire` 数组。下面的 `port.sv` 不含乘法、状态机或时钟。

```systemverilog
module Source(output logic signed [7:0] y[4]);
  initial for (int i=0; i<4; i++) y[i] = 8'(i+1);
endmodule
module Port;
  logic signed [7:0] a[4];
  wire signed [7:0] b[4];
  Source x(.y(a)), y(.y(b));
  initial begin
    #1;
    $display("src=%d logic=%d wire=%d", x.y[0], a[0], b[0]);
    $finish;
  end
endmodule
```

本次输出为 `src=1 logic=x wire=1`。这能在脱离上游时复现端口差异，尚未检验其他工具版本或原工程中所有数组连接。N0 保持原工程基线，另测显式连线和展平位向量。分别记录模拟器与适配层结果，禁止用替换后的输出覆盖原始失败。对 Xumi 的两种 RTL 都要核对符号位、位序、数组边界和结果时序。
