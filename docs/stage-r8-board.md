# R8 两种器件的实证与 MCU 布线

本轮用 ECP5 实现[归档 R8Top](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/r8/R8Top.xdl) 的完整 handoff 配置。当前[独立工程](../examples/r8/README.md)已更改缓存、片上互连和串口实现，下列布线数据只适用于原修订。**外部行为验收已改用[器件数字仿真](roadmap.md#第-29-至-34-阶段执行顺序)。** 本文保留早期带理想分频器的结果。当前以 [ECP5 整机](stage-33a.md)核对全部已用映射原语和适配后的布线连接，以 [HX1K 外设](stage-33b.md)独立核验解码位流。两项都直接观测串口、GPIO、复位和重启。供电、信号完整性和板上接线不计入数字模型。以下证据只覆盖工具处理的设计和数字模型。

## 修复版布线结果

[完整报告](../experiments/r8/board/mcu.json)和[可复算证据](../experiments/r8/board/mcu.json.gz)使用种子 41。共享 RAM 和异步 FIFO 的存储写口都按 rst_n 立即抑制。目标综合使用 689c2b94 开头的可执行文件摘要，随后用补全映射元数据的 86616c44 版本重新生成并校验源映射。两版 SV、输入文件和时钟约束相同，按后者的 write.async_assertion 字段与两个写条件逐项核对。这里的摘要标识编译器二进制，完整值见报告。

| 同域路径 | 布局上限预估 | 布线后上限 | 互连 | 最长时间 | 约束下裕量 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 系统 25 MHz | 24.87 MHz | 34.228 MHz | 21,442 ps | 29,216 ps | +10,784 ps |
| 外设 12.5 MHz | 179.53 MHz | 174.795 MHz | 3,831 ps | 5,721 ps | +74,279 ps |

- 系统路径从 R8Top.machine.cpu.instruction[21] 到 R8Top.machine.cache.d1.word2[4]。对应生成工程 PipeCore32.xum 第 30 行和 CacheLine.xum 第 15 行。互连占约 73%。布局时的失败预估在实际布线后转为通过。
- 外设路径从 R8Top.transmitter.phase[4] 到 R8Top.transmitter.queue.front[7]，对应生成工程 UartTx.xum 第 13 行和 Fifo2.xum 第 9 行。系统到外设最大延迟 3,021 ps，反向 1,952 ps，跨域没有签核裕量。
- 布线使用 13,999/83,640 个 COMB、3,062/83,640 个 FF、514 个 RAMW、7 个 I/O、1 个 CLKDIVF 和 2 个 DCCA。系统域 3,011 个 FF，外设域 51 个。存储映射出 514 个 TRELLIS_DPR16X4，未用 DP16KD 块 RAM。物理网表中有 209,634 个路由开关连接。
- 封装层和 ECP5 映射后模型各通过 6,715 拍，看门狗高 1 拍，GPIO 高 16 拍后释放，串口完成三帧。请结合[整机验证](../experiments/r8/hardware/README.md)检查固件路径。时序为静态分析，回放使用无延迟逻辑模型。

## 板级边界

[预登记](../experiments/r8/board/protocol.md)采用 [ULX3S v2.x 和 v3.0.x 管脚表](https://github.com/emard/ulx3s/blob/master/doc/constraints/ulx3s_v20.lpf)，目标模型为 LFE5U-85F-6CABGA381。9a [目标选择](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/r8/board/target.toml)锁住器件数据库、[原语包](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/r8/board/cells.toml)和工具。20 个 Xumi 定义、23 个实例含顶层。CODE 和 DATA 各 1 KiB，无调试扫描。生成器、固件和板级测试的输入摘要一起核对。

- [封装层](../examples/r8/board/board.sv)把 G2 的 25 MHz 接到 sys_clk。CLKDIVF 二分频得到 io_clk，两个域同源。nextpnr 从[引脚约束](../examples/r8/board/board.lpf)推导 12.5 MHz。逐位检查 DCCA 与 CLKDIVF 连接，核对两个域均符合 [Xumi 周期](../examples/r8/board/board.xumt)，按每个触发器的时钟连接统计覆盖。
- 复位 D6 低有效，向 L4 发送 500 kbit/s 8N1。B11 双向引脚由 TRELLIS_IO 接收、驱动和三态控制，本工程选择弱下拉。B2、C2、C1 分别输出完成、故障和看门狗状态。引脚仿真用 tri0 表示无外部驱动时的数据。另在无下拉的独立模型验证高阻、外部输入、内部驱动、争用及恢复，共 7 项。
- [测试台](../experiments/r8/board/pins.sv)在系统时钟运行中释放复位，直接按发送位中心解码 52 38 0a，检查无额外发送、无未知位、看门狗单拍、GPIO 先高后释放及完成标志。分频器使用本测试的理想二分频行为模型，I/O 用 Yosys ECP5 单元模型。SV 和映射 JSON 重新导出的网表分别运行。另有[四路外部引脚验证](../experiments/r8/hardware/README.md)。
- 同域裕量按实际要求周期减去路径各段之和，并与工具上限频率和日志交叉核对。另存两个域互通和四组输入输出的最大延迟，不对其推算裕量。未做保持、多角、恢复移除、亚稳态和板级 I/O 预算签核。Trellis 文本配置记录了器件及布线，未生成可烧录位流。

## 换器件对照

将[阶段 11](stage-11.md)的名义 UART 切换到 ECP5。保持 Xumi 与 40 ns 约束相同，包含源码注释的 SV 也逐字节相同。ECP5 使用独立[13 脚封装约束](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/r8/board/uart.lpf)，结果与整机的 7 脚配置分开。见[原始对照](../experiments/r8/board/uart.json)。

| 目标 | 时序单元 | 物理资源 | 寄存器最长时间 | 裕量 | 来源 |
| --- | ---: | --- | ---: | ---: | --- |
| iCE40 HX1K | 36 FF | 57 LC | 6,423 ps | +33,577 ps | phase[1] 到 queue.front[3] |
| ECP5 85F | 36 FF | 67 COMB | 4,682 ps | +35,318 ps | phase[4] 到 queue.front[2] |

两组起点均在 [UartTx 第 12 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/uart/UartTx.xdl#L12)，终点在 [Fifo2 第 8 行](../examples/fifo2/next.xum#L8)。各自按映射后的实际单元和同一源对象回查。不同架构的 LC、COMB 打包口径不同。这组数据只说明单个设计在固定器件、速度模型和种子下的差异。

复位修复和映射元数据更新后，用同一版 86616c44 编译器另行重跑两种器件上的 UART。iCE40 的两档时序和位流读回、ECP5 的布线和回源均保持一致。两份 JSON 摘要与各自初次归档逐字段对照时，只有编译器身份和证据摘要变化。

## 从物理单元找回寄存器

本例中 ABC9 会消掉关键寄存器 Q 的原始别名，物理单元名可能长达数百字符。一个 always 块又可能对应多个寄存器，CacheLine 还有四个实例。仅靠最后的名称或整段代码位置会产生歧义。

[复核代码](../experiments/r8/board/trace.py)先在 FF 映射后、查找表映射前记录 Q 位与网名。第二次诊断综合启用 [Yosys autoname 调试日志](https://github.com/YosysHQ/yosys/blob/v0.52/passes/cmds/autoname.cc)，恢复内部 FF 号到最终单元名的映射。诊断综合必须与实际布线用的 mapped.json 逐字节相同，再核对 FF 类型、源区间、Q 位、SV 声明、Xumi 角色和实例。归档只保留被查询端点和两份中间产物的摘要。无法恢复位号时单列进程和候选实例。

## 同一网表的布局敏感性

下面两项是**复位修复前的历史数据**。旧输出在异步复位断言和上升沿重合时可能额外写入 RAM。此处的固件同时通过封装层与器件网表仿真，每条 6,715 拍，GPIO 驱高 16 拍，看门狗只触发一拍。这条正向轨迹未覆盖复位与写入同沿的反例。

| 历史种子 | 系统布局预估 MHz | 布线后 MHz | 系统延迟与裕量 ps | 外设延迟与裕量 ps |
| --- | ---: | ---: | ---: | ---: |
| [41](../experiments/r8/board/before-reset/seed41/mcu.json) | 24.57 | 33.750 | 29,630 / +10,370 | 5,309 / +74,691 |
| [67](../experiments/r8/board/before-reset/seed67/mcu.json) | 20.66 | 29.712 | 33,656 / +6,344 | 5,400 / +74,600 |

仅更换布线种子，两次均沿用同一 mapped.json。系统最大路径延迟相差 4,026 ps，其中互连从 23,023 变为 27,311 ps，单元部分略降。布局估算都低于 25 MHz，实际布线达到要求。预估不能替代布线。两次均使用 14,435 COMB、3,062 FF、514 RAMW、1 CLKDIVF、2 DCCA、7 I/O。

种子 41 的系统路径从 R8Top.machine.cpu.instruction[23] 到 R8Top.machine.cache.d0.word1[17]，对应生成工程 PipeCore32.xum 第 30 行和 CacheLine.xum 第 14 行。种子 67 由 instruction[21] 到同一个 d0 的 word2[10]，终点改为第 15 行。

## 离线复核与重跑

从仓库根运行，下列离线命令需要 Python 3.11+。压缩证据包含完整关键路径报告、SV、源映射、实际引脚、时钟连线与资源投影。大型映射网表、物理网表和配置文件保留 SHA-256，需重跑工具才能复查完整网络。

```sh
python3 -m unittest discover -s experiments/r8/board -t .
python3 -m experiments.r8.board --check
python3 -m experiments.r8.board --case mcu --check experiments/r8/board/before-reset/seed41
python3 -m experiments.r8.board --case mcu --seed 67 --check experiments/r8/board/before-reset/seed67
```

工具需要 Yosys 和 yosys-abc 0.52、Icarus 12.0、nextpnr-ecp5 与 chipdb 0.9-3。Yosys 模型及 ECP5 数据库摘要由包固定。系统装在 /usr 时无需额外配置。若沿用[阶段 11](stage-11.md)的本地解包环境，另把 nextpnr-ecp5 及 nextpnr-ecp5-chipdb 解包到 `.tools/ecp5-0.9/`，并设置下列环境。bwrap 只在该子进程的视图中提供固定路径的数据库。

```sh
export XUMI_ECP_ROOT="$PWD/.tools/ecp5-0.9/usr"
export PATH="$XUMI_ECP_ROOT/bin:$PATH"
cargo build --release --locked --bin xumi --target-dir target/r8
python3 -m experiments.r8.board --compiler target/r8/release/xumi --out target/r8/board
python3 -m experiments.r8.board --check target/r8/board
```
