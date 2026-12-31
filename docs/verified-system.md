# 用 HX8K 验证带启动 RAM 的 RV32I 系统

**主验证器件为 iCE40 HX8K-CT256。** [本工程](../experiments/verified_system/Board.xum)把原有的 [RV32I 多周期核](https://github.com/DreamZora/xumi/blob/legacy_v1.0.1/examples/rv32/Core32.xdl)、寄存器组、译码、立即数、运算单元和字节通路接到[单笔总线](../experiments/verified_system/Fabric.xum)、共享启动与数据 RAM 和 [APB GPIO](https://github.com/DreamZora/xumi/blob/legacy_v1.0.1/examples/mcu/ApbGpio.xdl)。这套单钟系统可以完整放入器件，装载真实固件，使用原始器件模型和位流解码双重验证。没有援引 R8 上的 ECP5 适配结果。R8 的双钟、缓存、DMA 与加速器另做逻辑验证，不计入这里的数字器件覆盖。

[正式包复验](../experiments/verified_system/results.json)使用冻结修订 `1957cad3` 的 `xdl 1.0.1` 工程包 `708fcb5f` 重新执行，结果除程序身份外与 `23a663c5` 和 `d01722c3` 一致。静态程序 SHA-256 为 `a6eafa8abd91c293bc47568f4f3124fe3b624c3bc5cbc20b98e69a73cff69d34`。重新汇编和链接固件，从 Xumi 解释、导出、映射和布线一直运行到位流故障注入与恢复。与[1.0.0 对照](../experiments/verified_system/rehearsal.json)逐项比对，除程序身份外的归档字段完全一致。1.0.1 的 25 MHz 约束、两块 RAM 的 8,192 位内容、全部正常与故障轨迹都通过。

## 观察到什么

- [固件](../experiments/verified_system/boot.S)以 Clang 和 LLD 编译链接，20 个 RV32I 机器字与独立清单完全一致。共享 RAM 的 256 个 32 位字中，代码从 `0x80000000` 开始，常数位于 `0x80000380`，最后两行作为数据区。APB 在 `0x40000000` 读写输出锁存器，在偏移 4 读取开关。
- [独立判据](../experiments/verified_system/oracle.py)按指令和总线合同手工展开循环、写掩码、APB 建立与访问周期，预期不取自任何生成的 RTL 或仿真输出。两次启动的输入分别为 `0x25`、`0xb6`。第二次复位后先从保留的 RAM 末行加载，再执行整字、第二字节和上半字更新。两次都执行到 `ebreak`，此时的灯值分别为 6、119。没有重新装载 RAM。
- 312 拍内共发出并收到回复 76 笔，其中取指 52 笔、APB 访问 8 笔。50 条指令提交，两次 `ebreak` 分开检查。12 笔写的字节选通 `0xf`、`0x2`、`0xc` 分别出现 8、2、2 次。
- [测试台](../experiments/verified_system/bench.v)按逻辑信号或独立的封装插座顺序取样。96 个引脚含 10 个输入和 86 个输出。每个观察点逐项检查请求、响应、地址、字节选通、载荷、提交、状态、APB 控制和灯值。首次复位沿前无逻辑预期，从首次复位沿后开始得到 623 组观测。出现 X、Z、漏拍或引脚位次不同均拒绝。

## 直接执行原始模型

使用 Yosys 0.52 随附的 `ice40/cells_sim.v`，摘要为 `b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527`。按[已验证的原始引脚模型用法](stage-53io.md)选择 Icarus 的 Verilog-2005 模式。没有修改模型文件、补接信号、替换未知位或跳过预热帧。器件选择和映射选项全部位于工程验收工具。

| 实现视图 | 检查 |
| --- | --- |
| Xumi 解释器 | 312 拍逐项核对，实体 Verilog 与源码映射联合复核 |
| Verilog、Yosys 器件网表 | 从同一份输入重放。映射使用 3,321 个 SB_LUT4、2 块 SB_RAM40_4K，检查 VVP 实际展开的每类实例数 |
| nextpnr 布线网表 | `synth_ice40 -nocarry`，种子 41。4,387 / 7,680 LC，2 / 32 RAM，96 个 SB_IO，6 个 SB_GB。两个 ICESTORM_RAM 内部各实际展开一个 SB_RAM40_4K |
| 打包与回读 | icepack → iceunpack → icepack 字节相同。用独立封装引脚表和 `icebox_vlog -D -c` 解码，严格驱动检查通过。直接使用解码结果，无 Verilog 重写。去掉模型后专门检查两个 RAM 实例都无法展开 |

[原始实跑](../experiments/verified_system/rehearsal.json)中，Verilog、映射、布线和解码输出的每份[正常轨迹](../experiments/verified_system/nominal.trace.gz)均与独立判据相符。25 MHz 约束下 nextpnr 给出的同域建立频率估计为 28.553 MHz。功能回放没有注入路径延迟。这个数值只说明本次种子的同域建立检查，没有测量板级输入输出、保持或物理芯片。

### 逐位验证 RAM 和恢复

两块均工作于 256×16 模式，读写都在上升沿。按 Yosys 单块数据位排列分别从 32 位镜像求出两组 16 个 INIT 字段，逐位核对映射、布线和回读的 8,192 位。低半字在 X8/Y19，高半字在 X8/Y17。只翻转回读配置中低半字的 `INIT_E[0]`，重新打包并重新解码。该位对应 `0x80000380` 的最低位。首差为第 37 拍沿后的读回复，从 `0x609ba7d4` 变为 `0x609ba7d5`。后续运算和 GPIO 结果也逐拍对照[完整故障轨迹](../experiments/verified_system/bad.trace.gz)。在损坏的读回数据上再次翻转同一位，恢复后的位流和全部观测均与原件逐字节相同。

### 另一种布局为什么拒绝

[保留的默认进位对照](../experiments/verified_system/rejected-carry.json)在相同 25 MHz 约束、程序和种子下，使用 4,364 LC，报告 31.052 MHz。映射和位流解码重放一致，布线 JSON 却在 X11/Y15/lc4 上使用 COUT、没有连接 CIN 且未声明常量进位。原始 ICESTORM_LC 模型在该位置会读取悬空输入。第 22 拍沿后 APB 写请求的地址为 `4000000X`，预期为 `40000000`，选择信号也变为未知。该配置未通过。验证工程改用工具原生的 `-nocarry`，增加 23 个 LC，去除了这条悬空路径。同一份原始 RAM 模型在两种布局中都能执行。没有将问题归为硬 RAM 缺模型，也没有更改通用编译器默认映射。

## 在仓库根重建

需要 Python、Clang 和 LLD 的 RV32I 目标、llvm-objcopy、Icarus、Yosys 和 [IceStorm 与 nextpnr 工具环境](stage-11.md)。支持通过 `XUMI_ICE_ROOT` 传入与归档一致的工具根，此时另需 bubblewrap。离线审查按 `6c48ab73` 核对首次回放的 12 份输入。下列重建命令从 Git 读取 `1957cad3` 的同一组文件；`compiler` 指向 1.0.1 正式程序。工作目录须尚不存在。

```sh
python3 -m unittest experiments.verified_system.test_system
python3 -m experiments.verified_system.audit --historical
python3 -m experiments.verified_system.audit
python3 -m experiments.verified_system --historical --compiler "$compiler" --work target/hx8k-system
python3 -m experiments.verified_system.audit --compiler "$compiler" --record target/hx8k-system/results.json
```

要验证工作区的电路，请省略 `--historical`，使用当前程序和另一目录，例如 `python3 -m experiments.verified_system --compiler target/release/xumi --work target/hx8k-current`。独立判据仍检查固件、引脚和位流；这份新报告不能替代 1.0.1 的审查记录。

另行重现已拒绝的进位配置可在运行 `experiments.verified_system` 时换用独立工作目录并加 `--carry-diagnostic`。此时检查器只确认特定故障按原样重现。该诊断退出零不代表布线网表通过。
