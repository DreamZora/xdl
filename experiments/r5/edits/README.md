# R5.4　两份固件往返换总线

在一个常驻的 `xdl --session-v1` 进程内换总线、换程序、注入故障并恢复。每个请求另起一个全新进程对照。使用 [R5.1 固件和有序事件](../README.md)与[寄存返回的 AHB-Lite 整机](../system.py)，顶层始终叫 `NativeMcu`。每次仿真从初态开始。这里测构建一致性和失效范围，未计时。

## 复测

从仓库根执行。离线测试使用 Python 3.10+ 标准库，重建四组输入，检查图、摘要、失效集合、故障位置和原 AXI 双 RTL 归档。真实会话在 Linux 上用 XDL 0.6.0 的解释器。若编译器二进制不同，应将 `tools` 中的差异和其余结果分开审阅。

```sh
python3 -m unittest discover -s experiments/r5/edits -t .
cargo build --locked --release --bin xdl
python3 -m experiments.r5.edits --json target/r5-edits.json
diff -u experiments/r5/edits/results.json target/r5-edits.json
```

[归档](results.json)来自 [1436bab 的执行脚本](__main__.py)。共 19 对请求，包括下表 7 次完整工程构建，以及两版中断系统各 3 次故障与 3 次修复。每次成功均检查冷暖进程的 IR、映射、V 和 SV，逐拍核对沿前和沿后全部引脚、末尾 256 拍复位扫描与完整结束记录。轮询 386 个事件和中断 403 个事件分别与原系统一致，TX、ROM、RAM 一并核对。

| 请求顺序 | 执行拍，不含扫描 | 重建定义 | 复用定义 |
| --- | ---: | ---: | ---: |
| AXI 轮询 | 1,702 | 30 | 0 |
| AHB 轮询 | 1,509 | 6 | 23 |
| AXI 轮询恢复 | 1,702 | 7 | 23 |
| AXI 中断 | 1,761 | 2 | 28 |
| AHB 中断 | 1,562 | 6 | 23 |
| AXI 中断恢复 | 1,761 | 7 | 23 |
| AXI 轮询恢复 | 1,702 | 2 | 28 |

## 修改范围与交付验证

**F14**　[独立计算](./__init__.py)按变动的文件、镜像消费者及其祖先推导失效集合。切入 AHB 新建 `AhbBridge`、`AhbFabric` 和 `CoreAhb`，并重建同名的 `CoreFabric`、`Mcu` 与 `NativeMcu`。切回时恢复四个旧定义与三个同名定义。只换程序仅重建 `BootRom` 与 `NativeMcu`。每次切回都重新生成工程，比较源码、清单、镜像、测试向量、输出与轨迹摘要，并用首次保存的完整交付物再次验收。

[34 次拒绝检查](checks.py)全部通过。每次负例都要求失败退出、无标准输出且错误类别和对象匹配。

- 四个工程各自单独在 `Mcu.xdl`、`code.hex`、`data.hex` 末尾多加一个换行，再分别还原。即使逻辑与字值未变，旧映射也因原始字节不同而报 `E_STALE_MAP`，指出 `Mcu.xdl`、`CODE` 或 `DATA`。另将映射中的 `NativeMcu.board` 指向 `BootRom`，检查拒绝位置为 `paths`。
- 六次工程变更各用上一步的映射验一次，再在正确映射下单独换入旧 SV 与旧 V。旧映射报告源码或 CODE 失配，两种旧输出分别被 `E_STALE_RTL` 拒绝。

**F01、F18**　按导出的 XDL 逐文件计，保留 23 个，改写 3 个，移除 4 个，增加 3 个。用 Python `SequenceMatcher(autojunk=False)` 按整行匹配，替换分别计入删除和增加，得到删除 739 行、增加 459 行。两份程序一致。统计不含 Python 生成器、清单、向量或镜像。

| 结构 | AXI | AHB |
| --- | ---: | ---: |
| XDL 总行数 | 2,900 | 2,620 |
| Mcu 端口，含时钟复位 | 155 | 128 |
| 子实例数，按路径 | 31 | 28 |
| 输入绑定，另计控制 | 348 | 267 |
| 控制绑定 | 54 | 48 |
| 全部实例含顶层的 IR 节点 | 5,989 | 5,615 |

AXI 版的第二个主端口虽空闲仍占接口和仲裁逻辑。AHB 版只有单主。差值同时包含拓扑和协议变化。IR 节点按实例累加，不能推算面积或频率。实际综合另见[硬件验收](../hardware/report.py)。

## 首差与回退

**F01、F04、F05**　中断程序在两版系统各做三次单处接线变更。故障返回不得包含交付物，诊断与首差前的完整轨迹要和冷进程一致。表中位置为 XDL 行号，拍号从 1 起。

| 注入 | AXI | AHB | 还原 |
| --- | --- | --- | --- |
| UART 的 psel 接 32 位 pwdata | Mcu:203，ApbUart:4 | Mcu:165，ApbUart:4 | 原计划复用，重建 0 |
| UART 的 psel 接总线公共 psel | 第 161 拍 tx，NativeMcu:320 | 第 143 拍 tx，NativeMcu:255 | 重建 Mcu 和 NativeMcu |
| mtval 接同宽的 mepc | 第 416 拍 mtval，NativeMcu:342 | 第 370 拍 mtval，NativeMcu:277 | 重建 Mcu 和 NativeMcu |

宽度错误在绑定时由 `E_TYPE` 同时给出实参、形参和实例。两个同宽故障都已建成可仿真的计划，`E_MISMATCH` 定位到顶层观察点。错误片选使 TX 提前变低，异常记录中本应为 0 的字段出现 `0x80000100`。实际改动分别在 AXI 的 Mcu:203、385 和 AHB 的 Mcu:165、347。诊断仍需从观察点回溯至驱动端。可复用的端点检查应验证选择归属，带名观测也应保留字段来源。这里仅用整机引脚发现首差，协议层的响应归属和等待检查见[独立解码器](../decoder.md)。
