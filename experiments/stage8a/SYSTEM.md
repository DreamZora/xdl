# 8a　四种输出的整机对照

[整机回归](system.py)固定 [R6a.2 的十槽 MCU](../../docs/stage-r6a2.md)、外部存储、串行输入和观察点。每组地址只导出一次硬件，同一份文件分别运行中断和轮询固件。Rust 从 Xumi 直接写出 SystemVerilog、Verilog-2001、字级 RTLIL 和逐位门级 RTLIL。Yosys 和 Icarus 只用于检查交付的文件。

## 从仓库根复测

需 Linux、GNU time、Python 3.10+、Yosys、Icarus 和支持 RV32I 的 LLVM 工具。为保持 ELF 摘要一致，复现环境用 Clang、LLD 和 LLVM 二进制工具 21.1.8。短测运行原地址中断固件的四种原始输出，共用完整激励。可加 `--target sv`、`v`、`rtlil` 或 `gates` 做单路径排查，单路径不检查四种输出的共同映射。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/stage8a -t . -p 'test_system*.py'
python3 -m experiments.stage8a.system --compiler target/release/xumi --quick
python3 -m experiments.stage8a.system --compiler target/release/xumi --json target/stage8a-system.json --cost target/stage8a-system-cost.json
python3 -m experiments.stage8a.system_fsm --compiler target/release/xumi --json target/stage8a-system-fsm.json
```

## 如何判错

1. [检查输入](system_cases.py)。重新生成源文件和工程清单，构建 ELF 和机器码镜像，用独立模型生成沿前和沿后向量，核对总线、服务顺序、UART 和 RAM 签名。逐项比对 [R6a.2 记录](../../docs/measurements/rv32-r6a2.json)的输入和观察摘要，避免软件或判据漂移。
2. [回读四份文件](system_netlist.py)。以空 PATH 调用编译器。双 RTL 分别用对应语言模式独立解析，Yosys 对 RTL 执行 `proc`。直出用 `read_rtlil`，直接检查用户实例图、位序、顶层端口、原始单元类型和按实例展开的状态位。不能先用 `proc` 处理直出，它会调用 `opt_expr` 改写单元。门级原语每个引脚须为一位。
3. **分别重放。** 未综合的 RTL 直接送入 Icarus，直出由 Yosys 读回后用 `write_verilog -noattr` 交给同一测试台。每条路径还经 `synth -top Mcu -flatten -noabc` 独立综合，检查无组合环、无意外锁存器及外部 AXI 组合通路，再重放网表。首个复位沿查沿后，随后逐拍查全部沿前和沿后输出。四份固件合计 6,926 拍，每个目标各在综合前后重放一次。两份将认领改为字节读的镜像另各查 544 拍。
4. [核对来源](system_sources.py)。用 `netmap` 检查源文件和实际交付文件摘要，逐项核验直出声明、实例、引脚、临时线和生成单元。检查只覆盖优化前的对象，合并和删除另见[追溯试验](TRACKING.md)。

## 两类故障

- **F01 接口身份。** 固件未激活 SPI、I²C。交换这两条同宽的中断输入，行为检查可能看不出来。四份文件各自回读时都必须发现 `Mcu.controller.sources[2]` 的来源错误。再分别检查软件、定时器和外部中断到 CSR 的四层连接，以及返回的 `mepc`、`mcause`、`mtval` 顺序。Yosys 的位编号只在同一个模块内作比较。
- **F04 异常地址。** 临时把 `pending_value` 的加载错误地址按字对齐。中断核的非零偏移窄读必须在第 544 拍沿后把 `0x1079` 错报为 `0x1078`。[同步陷阱核的旧反例](../../docs/stage-r6a1.md#从失败回到源代码)必须在第 1,856 拍沿后把 `0x40000003` 错报为 `0x40000000`。先核对正确硬件的原始轨迹，再检查变异硬件的首错、信号和完整当拍输入。四种输出都要求定位到相同的实例和 Xumi 表达式。直出另查 32 位 D/Q 端点。故障只跑原始文件，未计入四份正常固件的拍数。

## 如何看成本

`--cost` 保存每份文件的一次观测。导出段包括新进程、解析、展开、生成和输出传输。Yosys 段包括读回、结构检查、JSON、综合及用于回放的 Verilog，两个阶段分别采集墙钟和峰值 RSS。Icarus 段按镜像分列，包含准备向量、独立解析、编译测试台和运行。ELF 构建、参考模型、映射核查和故障注入独立于这些时间。单次观测不用于切换默认后端。

[状态机专项](system_fsm.py)在各自独立的进程中读回同一文件，分别执行通常的综合与额外带 `-nofsm` 的综合。检查 [APB 桥](../../examples/mcu/AxiApb.xum)和[中断核](../../examples/rv32/IrqCore32.xum)两处 `phase` 的每一位均接不同的触发器输出，再比较剩余触发器总数。该对照用于解释 Yosys 重编码对计数的影响，未验证器件面积或时序。
