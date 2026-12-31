# 8a　Rust 直接输出字级与门级 RTLIL

**四种输出已在同一套单钟 MCU 上完成综合前后的逐拍对照。** Rust 从检查后的 Xumi 硬件图直接写出 `.il` 和 `.gates.il`。生成过程可在空 `PATH` 下运行，不启动 Yosys、Icarus 或其他编译器。默认仍输出 SystemVerilog。ROM 和 RAM 暂由外部环境驱动，原生存储留给 8b。

## 如何使用

```sh
cargo build --release --locked
target/release/xumi examples/adder/next.xum -P W=65 --emit rtlil -o target/adder.il
target/release/xumi examples/adder/next.xum -P W=65 --emit gates -o target/adder.gates.il
target/release/xumi examples/adder/next.xum -P W=65 --emit netmap -o target/adder.netmap.json
target/release/xumi examples/adder/next.xum -P W=65 --verify-map target/adder.netmap.json --verify-rtlil target/adder.il --verify-gates target/adder.gates.il
yosys -p 'read_rtlil target/adder.gates.il; hierarchy -check -top Adder; check -assert; stat'
```

| 选项 | 输出规则 |
| --- | --- |
| `--emit rtlil` | 保留宽位算术、无符号比较、选择器和寄存器。操作数宽度与结果宽度分别给出。切片和拼接使用连线 |
| `--emit gates` | [按位执行无符号算术](../src/rtlil/bits.rs)，以进位链实现加减法，树形归约比较。仅允许单比特 AND、OR、XOR、NOT、MUX、触发器、锁存器和用户实例 |
| `--emit netmap` | 在[双 RTL 位置表](stage-rtl-map.md)上增加 `rtlil` 和 `gates`。同时记录四份输出摘要、文件内绝对行号、实例、引脚、驱动和生成对象。`--emit map` 保持旧格式 |

[输出器](../src/rtlil.rs)逐个生成特化定义，实例保留调用关系和各自的状态。双 RTL 与两种网表使用相同的模块符号、信号名和 `实例$返回端口` 规则。RTLIL 使用反斜线标识用户对象。私有线和单元以 `$xumi$` 开头，编号只在当前定义内有效。跨编辑比较时使用特化、实例路径、端点与位号。

[时钟逻辑](../src/rtlil/state.rs)按原有触发沿、复位方式、极性和初值生成状态单元。`async_sync` 每域一条独立的两级释放链，`sync_level` 有两个同步级。`--no-source-comments` 只去掉 `src` 属性，保留 `ASYNC_REG` 和外部位置表。两种直出都拒绝双沿更新和 `--sim-rtl`。RTLIL 位宽受有符号 32 位字段限制。为避免在展开前分配过量内存，每个定义的位展开预算为 1,048,576，字级累计常量宽度，门级累计信号和表达式节点宽度，超过报 `E_TARGET`。此值不代表门数、实例上限或器件容量。

[常驻接口](stage-7d2e.md#直接使用)支持 `"emit":["sv","v","rtlil","gates","netmap"]`，单目标会话也可使用各个新选项。程序接口为 `Build::rtl`、`Build::netmap` 和 `Build::verify_netmap`。仅验证映射时不读取磁盘中的网表。附加 `--verify-rtlil`、`--verify-gates` 才比较实际文件，选项必须和生成时一致。过期映射报 `E_STALE_MAP`，文件不符报 `E_STALE_RTL` 和首个不同位置。

## 功能与等价检查

[复测命令](../experiments/stage8a/README.md#从仓库根复测)对应代码修订 `aefedfedb247`，编译器实现 `7c7d16bf7f31`。Linux x86-64、Rust 1.93.1、Python 3.14.4、LLVM 21.1.8、Yosys 0.52、Icarus 12.0。下表的重放量均为每种直出在原始和综合后**各自**检查的数量。外部工具用 `read_rtlil` 载入，独立核对层次、端口、状态位和单元类型后，再用 `write_verilog -noattr` 将快照送入 Icarus。

| 记录 | 已验证 |
| --- | --- |
| [36 组共同电路](measurements/stage8a-small.json) | 每种直出 3,746 个样本，另有五组嵌套位宽共 190 个样本。技术映射前 36 组同拍等价，映射后 10 组组合 SAT、26 组复位基例与时序归纳，均要求非空断言。仲裁错接、错误复位、计数步长三个变异均检出 |
| [时钟与层次](measurements/stage8a-clocks.json) | 九组 194 个事件，另查同步器 34 个事件及关闭注释的 59 个事件。六个 Pair 配置 3,180 拍，改名时钟 530 拍，64 路计数器 66,131 沿，UART 28,900 拍 |
| [处理器部件](measurements/stage8a-parts.json) | 五个执行部件 8,847 个样本，AXI 桥 2,260 个，中断核 767 个，另在中断输入恒低时重放 38 种指令和 26 组停止转陷阱场景共 8,018 拍。合计 19,892 个样本 |
| [M 档集中器](measurements/stage8a-scale.json) | 30、31、32 组累计 4,347 拍。最大 1,056 个子实例、2,048 位独立状态。字级和门级文件各 190,424 和 1,187,602 字节。[逐位连接和计数](../experiments/stage8a/SCALE.md)与整机分列 |

证明范围限于[共同清单与所选映射规则](../experiments/stage8a/SMALL.md)。多时钟、部件、集中器与整机按独立激励验证。没有证明任意程序、重定时或任意 X/Z 输入下的等价性。

## 四种输出的整机对照

[整机记录](measurements/stage8a-system.json)锁定 [R6a.2](stage-r6a2.md) 的源码、ELF、向量与设备副作用。两版固件各跑 `0x1000` 和 `0x2000` 两组地址。四种输出每种在综合前后分别核对 **6,926 拍**，另有两组窄读反例各 544 拍。中断版依次服务 UART、两次 GPIO、软件和定时器，两版最终 1 KiB RAM 相同。下表为原地址，在 Yosys 通用综合中使用 `synth -flatten -noabc`。迁移后每列综合总条数均增加一条。

| 目标 | 文件字节 | 原始直出单元 | 综合后 JSON 总条数 | 其中触发器 | 加 `-nofsm` 后触发器 |
| --- | ---: | ---: | ---: | ---: | ---: |
| SystemVerilog | 146,438 | — | 12,742 | 2,347 | 2,340 |
| Verilog-2001 | 172,066 | — | 12,742 | 2,347 | 2,340 |
| 字级 RTLIL | 738,478 | 1,846 | 12,722 | 2,340 | 2,340 |
| 门级 RTLIL | 5,726,467 | 23,972 | 11,748 | 2,340 | 2,340 |

**7 个触发器的差异来自状态机重编码。** 两种直出均保留 2,529 位原始寄存器状态。[独立对照](measurements/stage8a-system-fsm.json)检查每个状态位的驱动。默认综合双 RTL 时，`bridge.phase` 从 2 位变为 4 位，`soc.core.cpu.phase` 从 3 位变为 8 位。两种直出仍为 2 位和 3 位。关闭 FSM 优化后，四条路径的这两处都恢复到 2 位和 3 位，其他触发器始终为 2,335 个。总条数含层次元数据，不能据此推算 FPGA 面积、频率或时序裕量。

## 追溯与语言反馈

[优化追溯](measurements/stage8a-tracking.json)检查同一夹具的十次新进程和常驻构建。改变源位置、特化、返回端口或约束再恢复，四份文件和位置表都与干净构建一致。注释开关两种模式下，Core32 分别核对 SV、V、字级和门级的 567、713、1,835、18,822 处位置。MCU 的两种直出另核对 7,220 和 49,849 处位置。

- **F01 端点。** 交换固件不启用的 SPI 和 I²C 两条线，单看固件日志可能漏检。按四种文件各自读回的连接核对，均报 `Mcu.controller.sources[2]` 来源错误，可回到生成的 `Mcu.xum` 第 283 行。对照[总线与中断的检查方法](../experiments/stage8a/SYSTEM.md#两类故障)。
- **F04 字节地址。** 故意抹掉访存地址低位，中断核第 544 拍 `mtval` 从 `0x1079` 错成 `0x1078`，四种输出都回到 [IrqCore32 第 143 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/IrqCore32.xdl#L143)。同步陷阱核的旧反例仍在第 1,856 拍出错，对应 [MachineCore32 第 133 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/MachineCore32.xdl#L133)。两份直出还逐位查 D/Q 接线。
- **优化后的来源。** 字级两个加法器经 `opt_merge` 合并，两条输出均保留。字级未使用的 XOR 被清理，门级同一 XOR 却能与加法器传播位合并。穷举 65,536 对输入确认功能，另外用一个无负载 OR 证明 8 个门确实被删除。[测试](../experiments/stage8a/TRACKING.md)只覆盖该夹具与指定优化步骤。通用映射描述优化前交付物，不能凭线名消失判断任意优化后的对象去向。

## 导出成本

[八轮交错测量](measurements/stage8a-exports.json)使用原地址 MCU，逐次与通过重放的同一文件核对 SHA-256。每种格式在每个顺位出现两次。冷进程含启动、构建和输出传输。常驻会话预热全部格式后使用不变的源码，计入请求、缓存复用、JSON 编解码和传输。末列是[单次外部流程](measurements/stage8a-system-cost.json)的读入、结构检查、综合及写出，不与前两列合并。

| 目标 | 冷导出中位数 ms | 常驻完整响应中位数 ms | Yosys 单次 ms |
| --- | ---: | ---: | ---: |
| SV | 7.25 | 0.86 | 3,499 |
| V | 7.68 | 0.95 | 2,962 |
| 字级 RTLIL | 9.57 | 3.97 | 2,451 |
| 门级 RTLIL | 30.13 | 31.20 | 8,148 |

门级文件约为 SV 的 39 倍，常驻复用仍需返回整份文本。这个负载下没有观察到门级整文件响应的提速。现有数据无法把 JSON、管道和生成器各自的耗时分离，后续可对照仅返回摘要和传输完整产物两种方式。保留 SV 默认值，日常编辑按需请求仿真或选定格式。

默认和 LLVM ORC 构建分别通过 211 和 230 项 Rust 测试，两版各有 3 项大型测试默认跳过，另在 release 下连同常规项运行全部 4 项边界检查。两版 Clippy 和格式检查通过。Python 实验集通过 579 项，另复测第五阶段 52 项与两种 RTL 的共同清单。

## 下一步

根据更新后的[主路线图](roadmap.md#实施顺序与依赖)，先完成 N1b 同钟父子异步复位与上游 PE、N2 完整阵列、DSP 和变长输出基线，再进行第一轮候选试验。8b 继续负责原生 ROM、RAM 与同步 FIFO。

本阶段为 [F02 的八个场景](language-feedback.md#f02-的适用边界)保留两处控制类对照。固定 [IrqCsr](../examples/rv32/IrqCsr.xum) 的 `mie` 更新与[控制器](../examples/interrupts/ApbIrq.xum)的挂起位，比较现有 `next`、库和通用候选。验证写意图、屏蔽、复位、认领同拍新边沿以及四种输出能否指回字段。仅这两处通过不足以决定扩充语法。
