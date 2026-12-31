# 46d · 组合算术、补码和移位

[std.math](../experiments/stdlib/std/math.xum) 提供六个普通 Xumi 试用组件。它们不需要编译器特例，也不依赖其他库。需要扩展、舍入和窄化时，由调用方显式组合 [std.numeric](../experiments/stdlib/std/numeric.xum)。两套库均保留显式位宽。

**工程取舍。** 只需要定宽饱和加减时可以直接选饱和输出。后面还要缩放或舍入时先保留完整精度。在两级 FFT 中，先扩一位再统一量化的四种输出与手写基线有相同的综合单元数和最长组合级数。提前分成两条通路会让直接门级多出 56 个组合单元。

## 接口

文件中写 `import std.math as M`，构建时传入 `--library std.math=experiments/stdlib/std/math.xum`。六个模块都是组合逻辑，默认 W=8，无时钟、复位、额外状态、握手、延迟拍或副作用。输入或控制变化会直接影响相应输出。下表的数据口均为 `uint[W]`，控制和标志为 `bit`。所有合同限已知输入，补码由调用方按位型解释。

| 组件 | 输入和输出 | 参数与代价 |
| --- | --- | --- |
| [XAddCarry](../experiments/stdlib/std/XAddCarry.xum) | `a + b + carry_in` 的低 W 位 `sum`、无符号进位 `carry_out`、补码溢出 `overflow`、无符号饱和 `unsigned_sat` 和补码饱和 `signed_sat` | W ≥ 1。中间加法 W+2 位，另有符号判断和边界选择 |
| [XSubBorrow](../experiments/stdlib/std/XSubBorrow.xum) | `a − b − borrow_in` 的低 W 位 `difference`、无符号借出 `borrow_out`，其余三口同加法 | W ≥ 1。对 b 取反，以反相借入驱动同库的加法器，借出取反相进位 |
| [XSignedOrder](../experiments/stdlib/std/XSignedOrder.xum) | 补码 `a`、`b` 的严格小于 `less`、`minimum` 和 `maximum`。相等时 less=0 | W ≥ 1。异号先看符号位，同号按无符号比较，按需保留选择器 |
| [XMagnitude](../experiments/stdlib/std/XMagnitude.xum) | `data_in` 的符号标志 `negative` 与无符号 `magnitude` | W ≥ 1。条件取负。最负输入的幅值恰为 2^(W−1)，W 位无符号数可以精确表示 |
| [XShiftBy](../experiments/stdlib/std/XShiftBy.xum) | `data_in` 固定移动 N 位，给出 `left` 与 `right`。控制 `arithmetic` 只影响右移 | N 默认 1，1 ≤ N ≤ W。常量切片和填充，最大拼接 W+N 位。固定移零位直接连线 |
| [XShift](../experiments/stdlib/std/XShift.xum) | 数据和控制同上，动态 `amount` 为 `uint[bits(W)]`，含 W 本身 | 1 ≤ W ≤ 64。按 1、2、4、8、16、32 位组合移位，最高选择位处理 64 及以上。综合可裁去常量选择和未用位 |

`carry_in` 和 `borrow_in` 取 1 时分别多加一和多减一。无符号和补码的溢出分开判断。8 位输入 127 加 1 无进位，但补码溢出并饱和到 127。位型 255 加 1 有进位，补码结果为 0。0 减 255 再借入 1，低八位为 0，仍有借出。

两种移位的左侧结果始终补零。右移在 `arithmetic=1` 时补符号位，负数等价于向下取整。距离达到 W 后只剩填充值。按模截断距离由调用者显式选择。例如 [Alu32](../experiments/stage46d/Alu32.xum) 仅保留 b 的低五位，再补零接到六位距离口，避免 32 被解释成全宽清空。

## 两类调用和对照

使用 Yosys 0.52 的 `synth -flatten -noabc`。每格是组合单元数和最长组合级数。SV、Verilog 和字级 RTLIL 分别测量后数值相同。末列为直接门级 RTLIL。触发器均已单列。逻辑级数不代表器件时序。

| 工程与写法 | FF | SV、V、字级 | 门级 |
| --- | ---: | ---: | ---: |
| 8 位饱和加减，原 XExtend + XNarrow | 0 | 130 / 14 | 77 / 13 |
| 同接口，直接取 signed_sat | 0 | 113 / 15 | 76 / 13 |
| RV32 ALU 原版 | 0 | 1175 / 29 | 995 / 43 |
| 换入移位、补码比较和加减 | 0 | 1158 / 29 | 983 / 43 |
| 两级 FFT 原版 | 134 | 1682 / 24 | 1194 / 21 |
| FFT 分开选择未缩放饱和与缩放结果 | 134 | 1594 / 26 | 1250 / 22 |
| FFT 先扩一位再统一量化 | 134 | 1682 / 24 | 1194 / 21 |

- [饱和加减](../experiments/stage46d/Saturate.xum)与[旧库组合](../experiments/stage46d/ref/Saturate.xum)共用 1,280 组 8 位输入。新接口减少组合单元，前三种输出多一级逻辑。该结果限定为无外部进位、借位且只观察两个补码结果和溢出。
- [ALU 原版](../examples/rv32/Alu32.xum)与替换版各核对 4,160 个输入。16 个操作码包括无效码，另查高位非零的全部 32 个移位量。这里验证运算部件，未重跑处理器整机。
- [FFT 原版](../examples/fft/Fft4.xum)与两种替换各跑 1,610 拍。[分路方案](../experiments/stage46d/Butterfly8.xum)把未缩放的补码饱和与缩放后的舍入结果分开选择。[保留宽结果](../experiments/stage46d/wide/Butterfly8.xum)先用 XExtend 符号扩展到 9 位，取定宽加减的低九位，再由 [Narrow8](../experiments/stage46d/wide/Narrow8.xum) 按级选择 XRoundEven，最后一次 XNarrow。正差 255 除以二取偶为 128，仍须饱和到 127。独立整数 DFT 判据核对频谱、两级裁剪与有效位。输入 1,530 帧，复位取消 1 帧，交付 1,529 帧。

## 验收边界

[复测命令](../experiments/stage46d/README.md)和[逐项归档](../experiments/stage46d/results.json)对应 18 组正常配置。共用 21,120 组输入，计入配对的原版和不同实现后每条路径 29,780 个样本。解释器和 LLVM ORC 各自核对预期。四种输出各在综合前后经 Icarus 12.0 回放，共 144 次正常回放。另有 9 个可编译故障，双引擎和 72 次硬件回放均在预定首差检出。包括借位极性、补码比较、幅值、饱和失效、静态填充、动态距离高位、算术右移和两种 FFT 错误。故障不计入完整轨迹数。

算术在 W=1、3、4 穷举两操作数和额外输入，另查 W=8、32、65。移位在 W=1、3、8 穷举全部输入、距离和填充控制，W=17、64 对定向输入遍历全部距离。独立拒绝未绑定、W 或 N 为零、固定距离大于 W、动态 W=65。额外 W=127 的算术 226 组输入通过解释器，ORC 因 W+2 达 129 位明确拒绝，该组不计硬件或 ORC 通过。

现有普通 Xumi 用无符号向量表达补码，没有原生补码比较与扩展规则。此版动态移位依赖手写固定层次，参数上界来自实现。若后续通用的静态展开或移位表达式可用，优先对照重复层次、宽度边界、未知控制、四路代价和两类调用。没有据此增设核心运算，也未验证四态等价、布线频率或功耗。
