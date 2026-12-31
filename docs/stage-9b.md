# 9b　可换寄存器原语与 PLL 派生钟

本页的 Python 适配器和目标包属于历史实验，以下命令在 `612db20c` 修订执行。当前示例用 [寄存器绑定](../examples/stage54bind/README.md)和 [PLL 扩展](../examples/stage54pll/README.md)。

**同一个 Xumi 寄存器实例可以按目标包切换实现。** 使用 iCE40 开源模型时，按同名端口直连只通过 14/16 组二态组合。由包生成 `E = enable | rst` 后通过 16/16，Yosys 综合后再跑也通过 16/16。另一组虚构 PLL 模型与 OpenSTA 分别核对了仿真边沿和一个 20 ns 主钟、一个 5 ns 派生钟。

[验收约定](../experiments/stage9b/README.md)和[本次归档](../experiments/stage9b/results.json)分开记录功能、物理连接、时钟及缺项。9b 在工程层使用 [9a 清单与版本锁](stage-9a.md)以及真实 Rust 编译产物。Xumi 核心、语言和编译器 CLI 未增加厂商分支。当前实现仅覆盖这个接口的一次叶模块替换、指定模型和精确整数倍频的测试工程。

## 寄存器怎样替换

- [SampleTop](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/SampleTop.xdl) 第 5 行调用 [SampleReg](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/SampleReg.xdl)。[实验目标 A](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/xdl.toml) 和 [iCE40 目标 B](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/ice40.toml) 选取[同一原语包](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/packages/cells.toml)内不同的候选。指定名称必须唯一，目标必须匹配。仿真模型按已选实现解析，外部模型需核对实际文件摘要。
- 两份工程均先用 Rust 解释器逐拍检查 48 条输入。再用真实 IR 验证时钟、复位、使能、位宽、状态和下一值的选择逻辑，以 L0 和映射确认子实例只出现一次，校验端口、Verilog 摘要及模块范围。[生成器](../experiments/stage9b/binding.py)只替换该叶定义，保留原顶层，输出 `SampleTop.sample.physical` 的引脚、调用位置及对应单元。端口连接只接受已知信号和至多两个输入的按位或。
- 每次都对照干净生成。A → B → A 的绑定缓存依次未命中、未命中、命中。两目标的原始 RTL 和映射相同，生成的绑定不同，回切后全部记录与首次一致。搬移工程并只给原语模型加一行注释，模型和包摘要改变，绑定缓存失效，原始 RTL 和行为保持。该缓存按三类包的依赖闭包保守失效，每次仍实际运行编译与仿真。

| 重放对象 | 通过组合 | 观察结果 |
| --- | ---: | --- |
| Rust 输出的原始 Verilog | 16/16 | 复位优先清零 |
| A 的 LabReg | 16/16 | 同步高复位，低使能保持 |
| B 的 SB_DFFESR 直连反例 | 14/16 | 第 12、13 组都错误保持 1 |
| B 的包生成补偿 | 16/16 | 高复位也打开使能 |
| B 的综合后 Verilog | 16/16 | 控制规律与原始 RTL 一致 |

[独立测试台](../experiments/stage9b/register.sv)每组先复位并种入旧值，再给待测输入。组合编号按旧值、复位、使能、数据从高位到低位排列。第 12、13 组均为旧值 1、复位 1、使能 0。将包中的补偿改回直连会令正常路径报 `E_SIM`，重现[先前的手写反例](../experiments/primitive_probe/README.md)。

Yosys 0.52 采用 `synth_ice40 -noabc -noabc9`。去除作用域记录后，实际网表含一个 `SB_DFFESR` 和一个 `SB_LUT4`。从端口位号追到触发器的 C、R、D、Q，E 接查找表输出。按有效输入和常量求值得使能真值 0、1、1、1。[回放程序](../experiments/stage9b/register.py)再将综合网表和同一模型交给 Icarus。这里只确认这份开源模型及该次综合，未核对厂商库、上电未知值、封装、实际布局布线或硅上优先级。

## 派生钟的两条证据

[时钟适配器](../experiments/stage9b/clocks.py)读取两个真实 L0 报告。顶层 `clk` 的 20 ns 是源，[FastToggle](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/FastToggle.xdl) 的 5 ns 是接收端要求。适配器以精确时间单位核对输入 50 MHz、4 倍、输出 200 MHz、0° 和占空比。组合后保留一个主钟及一个派生钟。接收端要求不会再创建主钟。它们是工程层关系，原有 Rust Timing IR 仍按原模块输出。

1. **行为仿真。** [LabPll](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/packages/LabPll.sv) 是独立实验模型。连续三个参考上升沿后锁定，每个有效参考沿产生四个完整输出周期。超过预期参考沿 1 ps 仍无新边沿就失锁。50 ns 和 230 ns 两次锁定，130.001 ns 和 290.001 ns 两次失锁。[测试台](../experiments/stage9b/clock.sv)逐个检查 28 个输出上升沿、28 个下降沿与 28 次 Xumi 接收器更新，停钟期间无输出边沿。复位由测试台在有效时钟采样后释放。将第二个上升沿延后 1 ps 即报首差。
2. **工具回读。** OpenSTA 2.0.17 加载同名同接线的结构视图与无延迟弧的引脚库。由 `report_clock_properties` 和 `write_sdc` 读回 `main` 的周期与波形 20 / 0 / 10 ns，`derived` 为 5 / 0 / 2.5 ns，后者源于端口 `clk`，4 倍作用于 `pll/FAST`。这只验证对象、时钟和约束。没有执行路径 STA。LabPll 没有厂商 VCO、抖动或物理锁定模型，不表示 iCE40 能实现该频率。

## L1 覆盖和故障

A 的[虚构弧数据](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/packages/lab.toml)只有钟到输出 150 ps、数据建立 90 ps 和使能建立 160 ps。分别相加得到 240 ps、310 ps 两项单元小计。复位建立、数据保持、使能保持、复位保持和互连共五项缺失。B 的八项全部缺失。两份报告均为 `incomplete`，没有给出路径裕量或可用频率。

15 项负控逐项记录在 `rejections`，覆盖设备不匹配、候选歧义、模型缺失或内容变化、漏接、过期 RTL、补偿退化、参数越界、未知关系、创建者冲突、输入错误、频率偏差、错误占空比和边沿偏移。把输入改成 10 ns 时实际重编 L0，报 `E_INPUT_CLOCK`。申请 199,999,999 Hz 不会被悄悄舍入。

## 从仓库根复测

需 Python 3.11 以上、Rust release 编译器、Icarus / vvp 12.0、Yosys 0.52。完整回读使用 OpenSTA 2.0.17。显式提供 Yosys 的 `ice40/cells_sim.v`，其 SHA-256 见[包声明](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage9b/packages/cells.toml)。本次使用 Linux 和 Python 3.14.4。用本机路径替换下列模型路径，仅对可信工程运行。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/project_manifest -t .
python3 -m unittest discover -s experiments/stage9b -t .
python3 -m experiments.project_manifest examples/stage9b/xumi.toml --compiler target/release/xumi
ice=/usr/share/yosys/ice40/cells_sim.v
python3 -m experiments.stage9b --ice40 "$ice" --sta sta --json target/stage9b.json
python3 -m experiments.stage9b --ice40 "$ice" --sta sta --check experiments/stage9b/results.json
```

`--keep 新目录` 导出各次绑定、锁、原始与综合后 Verilog、仿真连接、SDC 和引脚视图。省略 `--sta` 时跳过工具回读并标记 `not_run`。控制台单列四项端到端耗时，归档不含易变计时。两次完整重放输出逐字节相同。严格 `--check` 包括编译器、模型、工具版本和绑定摘要，重建后若不同应先核对差异。
