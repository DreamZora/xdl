# 正式标准库

使用 `--library-root stdlib`。本包只含两份库声明和三个普通 XDL 模块。下表是完整有效范围，正整数参数还受模块的 `where` 条件约束。超出范围会在展开时拒绝。

| 导入与模块 | 参数组合 | 默认值 |
| --- | --- | --- |
| `std.flow.XStored` | W 从 1 到 16 | W=8 |
| `std.numeric.XExtend` | (W,E) 为 (8,3) 或 (16,3) | W=8，E=3 |
| `std.numeric.XNarrow` | (W,N) 为 (9,8) 或 (13,8) | W=9，N=8 |

在源码开头写 `import std.flow` 和 `import std.numeric as Q`。调用时显式给出参数，例如 `flow.XStored[W = 9]`、`Q.XNarrow[W = 9, N = 8]` 和 `Q.XExtend[W = 8, E = 3]`。完整连接见 `examples/std/LimitStage.xdl`。

## XStored

上升沿单槽寄存，含 W+1 位状态。输入为时钟 clk、高有效同步复位 rst、valid_in、W 位 data_in 和 ready_out。输出为 ready_in、valid_out 和 W 位 data_out。除时钟和数据外均为一位。

首次同步复位后适用。复位优先并清空占用和数据。沿前每侧均以自身的 valid 和 ready 同为真判定传输。无直通，最早下一上升沿交付。满槽可同沿出旧入新。受阻时发送方保持有效和数据。ready_out 到 ready_in 有组合路径。空槽可见上次载荷，调用方以 valid_out 限定数据是否有效。

## XExtend 与 XNarrow

两者均为无状态组合电路，无时钟、复位、握手或存储副作用。输入 data_in 为 W 位，输出在同相位可见。XExtend 使用接线，W+E 位的 zero_ext 补零，sign_ext 复制输入符号位。XNarrow 使用比较和选择逻辑，low_bits 保留低 8 位，saturated 将有符号二进制补码截限在 −128 到 127，再用 8 位补码表示。单比特 clipped 仅在截限时为 1。

上述行为适用于已知输入。面积、延迟和时序取决于具体接法与器件。
