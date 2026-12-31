# 第 101 阶段　四种输出启动同一套 HX8K 固件

## 验收判据

沿用[首次启动 RAM 验证](verified-system.md)的 HX8K-CT256、种子 41、25 MHz、原始器件模型和[固定引脚](../experiments/verified_system/board.pcf)。冻结输入为 [Board](../experiments/verified_system/Board.xum)、[Fabric](../experiments/verified_system/Fabric.xum)、RV32I 核与 APB GPIO。[两次启动的独立预期](../experiments/verified_system/oracle.py)来自 20 条固定机器字的执行和总线协议。第 1 次启动停机时灯值为 6，复位后保留 RAM，第 2 次为 119。

1. 重新汇编固件，验证独立机器字、312 拍解释结果与四份生成文件的实际源码映射。双 RTL 各以独立语言模式解析、仿真。字级与门级 RTLIL 从文件直接读入 Yosys。
2. 每种输出分别通用综合和 `synth_ice40 -nocarry` 映射，记录逻辑及寄存器开销。通用网表、映射、布线及回读按[独立引脚顺序](../experiments/verified_system/check.py)核对每路 623 个采样点，拒绝漏拍和未知位。分开记录数字结果与同域建立估计。
3. 映射、布线、回读均应保留两块 256×16 上升沿硬 RAM 及 8,192 个初始位。仅翻转低半字 `INIT_E[0]`，重打包并解码后第 37 拍沿后应首次偏离，读回复 `0x609ba7d4` 变为 `0x609ba7d5`。按故障判据检查全轨迹。再次翻转后原始位流和所有引脚必须恢复。
4. 保留 Verilog 默认进位路径作负对照。已知布线模型在 X11/Y15/lc4 进位输入悬空，第 22 拍沿后地址和片选变为未知。复现该故障不计入正常路径通过。

## 映射到 HX8K 时保留存储结构

**本固件选 Verilog、SystemVerilog 或字级 RTLIL。** 三种格式都把 256×32 启动存储器映射为 2 块硬 RAM，通过布线、打包、回读、故障和恢复。门级 RTLIL 在交给器件工具前已经把 RAM 拆成触发器，装不进这颗芯片。四路在通用综合前后、器件映射后均通过 623 个观测点的独立核对。

[逐路数据](measurements/stage-101/devices/boot.json)使用开发程序 `b2cb48346dbc`。通用列来自单独的 Yosys `synth -flatten`，器件列直接从每种输出执行 `synth_ice40 -nocarry`。两次综合之间不传递网表。单元数均不含 `$scopeinfo`。

| 输出 | 通用组合 / FF | 器件 LUT4 / FF | 硬 RAM | 使用或申请的 LC | 同域建立估计 MHz |
| --- | ---: | ---: | ---: | ---: | ---: |
| Verilog | 14,963 / 9,488 | 3,321 / 1,265 | 2 | 4,387 | 28.553 |
| SystemVerilog | 14,960 / 9,488 | 3,351 / 1,265 | 2 | 4,417 | 28.118 |
| 字级 RTLIL | 14,962 / 9,484 | 3,345 / 1,261 | 2 | 4,410 | 28.003 |
| 门级 RTLIL | 14,557 / 9,484 | 11,555 / 9,484 | 0 | 申请 20,809，容量 7,680 | 放置失败 |

双 RTL 映射后比字级多出的四个触发器可以追到 [Core32.phase](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/Core32.xdl#L23)。四份源码映射均指向同一个三位寄存器。两份 RTL 经器件综合后，`cpu.phase` 的 8 个位置中有 7 个是实际的 `SB_DFF` 输出，另一个位置为 `x`。七个输出与 `accessing`、`data_wait`、`decoding`、`executing`、`fetch_wait`、顶层 `instruction`、`retire` 共线。两级 RTLIL 对应 3 个 `SB_DFFSR` 输出。网表内编号仅在本次综合中有效。

**首次停止在门级的硬 RAM 数量检查。** [原有门级合同](stage-8b.md#8b3-仿真与四种输出)规定存储阵列逐位展开。补查直接读入的网表，`Fabric` 的 256 个字按地址与独立镜像相符，8,192 位与 8,192 个使能触发器的 Q 脚逐一对应。器件映射后仍为 8,192 个 `SB_DFFE`。继续实际放置，nextpnr 报告没有足够的 `ICESTORM_LC`。该路没有布线和回读结果，不能用其他三路的位流代替。

**三条通过路径的故障首差均在第 37 拍沿后。** 每路正常、损坏、修复三份位流均重新解码并运行。错位、后续引脚变化和恢复后的原始配置与预期一致。独立的默认进位负对照复现第 22 拍沿后片选为 X、地址为 `4000000X`。虽然该对照只用 4,364 LC，建立估计达到 31.052 MHz，仍因布线数字模型偏差拒绝。上表建立估计仅针对种子 41 的同域路径。数字回放不含路径延迟，保持、外部接口及实板不在本项结论中。

## 从仓库根重建

使用[原始工具环境](verified-system.md#在仓库根重建)，另需 Python 3.10+。Icarus 分别以 Verilog-2005、SystemVerilog-2012 解析设计，再加测试台。器件模型统一用 Verilog-2005。工作目录应尚不存在。

```sh
source target/p38/env.sh
python3 -m experiments.stage101.devices.boot --compiler target/release/xumi --work target/stage101/boot
```

[检查程序](../experiments/stage101/devices/boot.py)将报告写入工作目录的 `results.json`。查看 `v/netmap.json` 核对源码与四份输出。各格式目录内的 `generic.json`、`mapped.json` 和 `route.log` 分别给出通用单元、器件单元和放置结果。成功布线的目录另含 `routed.json`、`timing.json` 与三组位流和轨迹。默认进位对照在 `carry/`。
