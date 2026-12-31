# 第 92 阶段　有符号舍入与饱和

**建议保留 `XRoundEven` 的进位位和 `inexact`，继续让调用方选择是否接 `XNarrow`。** 量化器要在舍入后裁到有符号范围，定时器要保留完整的正数周期并记录测量余数。两者共用纯组合舍入，无需语言或后端特例。结合[保留工程](stage-92-hold.md)和[独立修改](stage-92-edit.md)，该接口已进入[正式库，现名 round_even](../stdlib/std/round_even.xum)。

## 位宽和符号

[冻结候选](../experiments/stage92/candidate/std/XRoundEven.xdl) `9f303f4d` 沿用 `601edc18` 的实验实现，增加 `@verified(W == 10, F == 3)` 和 `@verified(W == 34, F == 8)`。两个参数都是正数，`where F < W` 保证至少保留符号位。其他合法配置照常展开并给出 `N_UNVERIFIED_PARAMS`。下面的[组合示例](../experiments/stage92/round/Pair.xum)在文件开头写 `import std.numeric as Q`。

```xumi
inst shift = Q.XRoundEven[W = W, F = F](data_in = data_in)
inst limit = Q.XNarrow[W = W - F + 1, N = N](data_in = shift.rounded)
```

- `uint[W]` 承载二补码。将有符号值除以 2 的 F 次方，就近舍入，正好一半时取偶数。小数部分非零时 `inexact=1`，与最终是否饱和无关。
- `rounded` 有 W−F+1 位。先符号扩展、再加进位。W=10、F=3 时，−4、−12、−20 分别得到 0、−2、−2。+511 得到 +64，若只留 7 位就会读成 −64。接 N=7 的饱和器后应得到 +63，`clipped=1`。−512 恰好得到 −64，两个标志都是 0。
- 无时钟、额外状态或副作用。代价来自余数检测、加一和选择。若输入是无符号数，应在送入前补零位，并按实际范围选择输出宽度。舍入不替工程决定裁剪范围、延迟和输出有效性。

## 最小边界与未知位

[验证脚本](../experiments/stage92/round/precision.py)用有理数直接取整，分别核对 `rounded`、`inexact`、`saturated` 和 `clipped`。十组 (W,F,N) 为 (2,1,1)、(3,1,2)、(6,1,5)、(6,3,3)、(6,5,2)、(10,3,7)、(10,3,8)、(34,8,8)、(65,1,64)、(129,64,32)。前五组穷举三值输入，两个 10 位组穷举二值输入。较宽组另取固定种子、进位、正负半数和上下限相邻值，部分未知样本包括未知符号、舍入位或最低位。各组均验证零触发器。

[独立二态证明](../experiments/stage92/round/evidence.py)用绝对值计算商、余数和符号对应的饱和界限。Yosys SAT 对每组生成的 Verilog 检查全部二态输入，四个输出均找不到反例。参数 W 或 F 取 0 的两例报 `E_PARAM`，F=W 和 F>W 报 `E_CONSTRAINT`，把 8 位结果直接驱动 7 位端口报 `E_TYPE`。五例都核对首个源码位置且无残缺产物。

**2,698 个全知样本逐位一致。6,200 个含 X 的样本没有错误确定位，但保守程度有差异。** [解释探针](../experiments/stage92/round/Probe.xum)用未写入的 RAM 产生 X，先核对实际输入。硬件仿真直接向同一组合电路输入相同位串。枚举每个含 X 输入的全部二态补全，只要某位的所有补全一致，该位就应当可以确定。表中按每个输出分别统计至少一位本可确定却输出 X 的样本数，同一行的数字不可相加。

| 路径 | 舍入值 | 余数非零 | 饱和值 | 裁剪标志 |
| --- | ---: | ---: | ---: | ---: |
| 解释器、原始 V、SV、RTLIL 各自 | 1,681 | 0 | 2,093 | 1,471 |
| 原始 gates | 591 | 0 | 1,626 | 1,234 |
| 综合后 V、SV、RTLIL 各自 | 134 | 0 | 1,219 | 1,125 |
| 综合后 gates | 214 | 0 | 1,293 | 1,205 |

例如输入 `0000000x00` 除以 8 时，0 和 4 两个补全都舍入为 0，解释器与原始双 RTL 却给出 `0000000x`。舍入值和饱和值的未知掩码不能跨表示假设相同。使用方应在输入有效时采样，不能把某条路径恰好消去的 X 当成初始化保证。

## 两个用途与调用者代价

[工程改写](../experiments/stage92/round/__init__.py)保持原例不变，在临时目录生成各组源码。每个写法都用[完整工程](../experiments/stage92/round/projects.py)回放解释器、双 RTL 和两级 RTLIL 综合前后，检查层次、端口和每拍沿后输出，从第二拍起也查沿前输出。第一拍复位前的状态未指定。

**卷积输出量化。** [原始 Quant](../examples/conv/Quant.xum)把补偏后的 32 位值乘 3，在 34 位下除以 256 并舍入。原工程的取值范围允许 26 位结果。为区分换饱和器、保留进位以及换舍入器三种影响，先用 [XNarrow（现名 narrow）](../stdlib/std/narrow.xum) 替换饱和逻辑，再把手写舍入扩至 27 位，最后换成库舍入。26→8 和 27→8 都在 `XNarrow` 声明覆盖之外，均检查到提醒。三种改写与原始 Quant 的 Verilog 均通过全输入 SAT，独立组合单元数依次为 663、670、670，原始为 720。四个完整 Conv 各自重放[独立参考](../experiments/conv/oracle.py)的 6,770 拍，并核对队列存储结构。

**发送符号定时。** 在[原有串口发送器](../examples/uart/UartTx.xum)和双槽 FIFO 上新增 `MeterTx`。这是本轮新增的定时需求，原发送器的分频值固定。外部提供 8 个符号用去的 9 位周期数，先把小于 8 的值钳到 8，再补零送至 (10,3) 舍入器。只在发帧时锁定 1～64 拍的符号间隔与余数标志，帧中输入变化不改动当前周期。独立参考用队列和逐位重复的串行线电平，不复用相位计数器。两组各 4,100 拍，含 35 次接收、3,193 拍有效受阻和 3 次复位，末尾排空队列和串行线。

下表每格为通用组合单元数与最长组合级数。触发器数在同一格式内不变，Conv 四列依次为 3,032、3,032、3,030、3,029，MeterTx 均为 46。Yosys 使用 `synth -flatten -noabc`，未测器件频率或物理面积。

| 调用者 | Verilog | SystemVerilog | RTLIL | gates |
| --- | ---: | ---: | ---: | ---: |
| Conv 原例 | 16,916 / 58 | 16,880 / 58 | 16,793 / 58 | 10,845 / 58 |
| Conv 26 位手写舍入 + XNarrow | 16,859 / 52 | 16,823 / 52 | 16,736 / 52 | 10,785 / 56 |
| Conv 27 位手写舍入 + XNarrow | 16,866 / 52 | 16,830 / 52 | 16,743 / 52 | 10,791 / 57 |
| Conv 27 位 XRoundEven + XNarrow | 16,884 / 52 | 16,830 / 52 | 16,743 / 52 | 10,791 / 57 |
| MeterTx 手写舍入 | 188 / 23 | 188 / 23 | 188 / 23 | 170 / 21 |
| MeterTx 库舍入 | 181 / 23 | 181 / 23 | 181 / 23 | 164 / 21 |

同为 27 位时，仅 Verilog 版 Conv 增加 18 个组合单元，独立 Quant 的计数看不出这笔成本。相对原例的节省主要来自换饱和器。非空非注释行按整个调用文件统计，Quant 从 17 行到 14 行，MeterTx 从 42 行到 41 行。

[四个故障](../experiments/stage92/round/evidence.py)都通过类型检查。解释执行首个 `E_MISMATCH` 均在沿后，Conv 改截尾时第 424 拍输出应为 31、实得 30，绕过饱和时第 144 拍应为 127、实得 66。MeterTx 改截尾时第 23 拍间隔应为 4、实得 3，反转余数标志时第 3 拍应为 1、实得 0。

## 复测

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

[工程对照](../experiments/stage92/round/projects.py) `1712b816`、[验证与归档](../experiments/stage92/round/results.json) `687163eb`、[强制 ORC](../experiments/stage92/round/orc.py) `97d1ca5c`。实跑使用 Python 3.14.4、Yosys 0.52、Icarus 12.0 和启用 ORC 的 `target/release/xdl`，程序 SHA-256 为 `0a10a11dcc1747cd50a4d8fd266ad89bf8aac060561a6239cf27c6e853b8fa6d`。ORC 在 9 组组合电路的 2,536 个全知样本及两个 MeterTx 各 4,100 拍通过。129 位超出 ORC 限额，两个带存储的 Conv 版本均在 TileQueue 的 act0 处拒绝。这三次 `E_TARGET` 单列，不计入仿真通过。

从仓库根运行，外部工具需在 PATH 中。默认使用冻结候选根，若按[第 92 阶段复测步骤](stage-92.md#复测)提取当时的正式库，可传 `--root "$old/stdlib"`。两条实跑命令均支持 `--compiler 路径`，最后一条需要启用 LLVM ORC 的构建。完整回放耗时较长，加 `--quick` 可省略六次整机回放，保留组合电路、证明、拒绝和故障定位。

```sh
python3 -m unittest discover -s experiments/stage92/round -t .
python3 -m experiments.stage92.round --check
python3 -m experiments.stage92.round.orc
```

### 修复实例端口宽度后的对照

[实参位宽修复](stage-92-port-widths.md) `8896eae0` 后，使用 `target/stage92/post/release/xdl`（摘要前缀 `00b635c73774`）重跑上述十组组合电路、六个完整工程、SAT、静态拒绝与故障注入。复测结果和原归档逐字节一致，SHA-256 均为 `727d907c6b6f386e7f058d6fd0ef815898c13bb984fbb61a94d6243c7e13a3bd`。另用 `target/stage92/postorc/release/xdl`（`cbbf94199f31`）复核 ORC，10,736 个样本和三次受控拒绝均复现。

十组 Pair 和六个工程写法分别导出四种格式，64 份新旧输出只有 MeterTx 库写法的 SystemVerilog 文本变化。舍入器实参从 `.data_in({z, span})` 变成 `.data_in(10'({z, span}))`，用显式位宽保护拼接结果。该例修改前已经能正确综合，本次回放未观察到功能或通用单元成本变化。
