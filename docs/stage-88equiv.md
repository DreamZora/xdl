# 88c　发行配置的四路硬件与源映射

**本页单独验收硬件和映射。** 沿用[交付对照的三个工程](../experiments/stage88release/README.md)与[第 74 阶段输入](../experiments/stage74systems/)。R6c 选两级核竞争固件，N4b 选中断固件，R8 选无调试口的双时钟整机。两份静态程序各在空目录独立构造工程，路径相对各自工程根。

- RC2 用[原包解出的程序](stage-83systems.md)，SHA-256 为 `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168`。
- 试验版只应用 [88b 补丁](../experiments/stage88stream/stream.patch)，按[同一发行配置](../experiments/stage88release/build.py)构建，SHA-256 为 `937b7c151028fc841d321a50acf7ade028c00c26cc7b23cc82b661785d767088`。

[分别导出](../experiments/stage88equiv/emit.py) SV、V、字级 RTLIL、门级 RTLIL、map、netmap、硬件 IR 和 Timing IR。三组共 24 对文件逐字节相同。两程序均用实际文件通过双 RTL 和四格式核验。除 IR 外的 18 对交付件以及全部 Xumi、镜像摘要另与[独立交付对照](../experiments/stage88release/results/controls.json.gz)交叉核对。

## 硬件证据

**24 次完整 Icarus 回放全部通过。** 使用 RC2 重新导出的文件，分别检查综合前与 Yosys `synth -flatten -noabc` 后的结果。SV 与 V 分别按 2012 和 2001 语法解析，两级直出由 Yosys 读回。试验版按相同文件摘要复用同一组回放，每个工程计四格式各两条。结果只覆盖以下数字轨迹和结构检查。没有做形式等价、器件映射或 STA。

| 工程 | 每条轨迹 | 每条核对 | 观测范围 |
| --- | --- | --- | --- |
| [R6c](../experiments/r6c/hardware/README.md) pipe/race | 2,775 拍程序及 256 拍扫描 | 6,061 个沿前后观察点 | 147 个输出、1,489 位。退休 581 条指令，4 次双主竞争，逐字核对 ROM 和 RAM |
| [N4b](../experiments/n4b/hardware/README.md) irq | 7,129 拍程序及 1,024 拍扫描 | 16,305 个沿前后观察点 | 174 个输出、1,694 位。核对 CPU、DMA、阵列与共享存储的事务及最终镜像 |
| [R8](../experiments/r8/hardware/README.md) handoff | 12,000 个系统钟上升沿、6,000 个串口钟上升沿 | 24,001 组外部采样 | 6 个输出引脚。第 257 号样本看门狗置位，第 9,577 号样本完成，继续接收完整的 `52 38 0a` |

R6c 用独立逐拍模型。N4b 先按 Python 参考逐拍核对解释器，再将完整激励和沿前后预期打包给 Icarus。两者均只跳过首次复位前的未定义状态。N4b 的门级原图和四份综合结果按[原夹具](../experiments/n4a/hardware/README.md)先反展开核对单比特图，再分组回放。本次没有追加逐位写使能对照。R8 用外部 GPIO 回送，逐位解码串口，比较全部八份轨迹。完成标志出现时第一帧尚未结束。

## 源位置与故障

[独立回读](../experiments/stage88equiv/mapping.py)用试验版导出目录。按 IR 实例图重建路径，除格式标识外逐字段核对单独生成的 map 和 netmap。核对声明、驱动与存储读写位置，按字检查门级存储行序和位宽。

初次套用[双 RTL 检查](../experiments/rtl_map/audit.py)时，R8 在 `AxiBridge$CLEAR_WORD$1025` 的信号清单检查停下。物理复位输入 `xumi$core$reset` 只出现在映射中，五个同步器的第一级则在 IR 信号和映射的生成项中分别记录。复核时逐一对应这些生成项，再按[物理复位判据](../experiments/r8/hardware/remap.py)检查 17 个同步释放引脚和两处写端的原始异步复位。R6c、N4b 完整保留原双 RTL 检查。

| 工程 | 定义 / 实例含顶层 | 存储体 / 字 | SV / V 区间 | 字级 / 门级定位 |
| --- | --- | --- | --- | --- |
| R6c | 14 / 14 | 2 / 512 | 2,293 / 2,498 | 5,246 / 108,845 |
| N4b | 32 / 65 | 13 / 1,553 | 4,147 / 4,582 | 8,874 / 353,506 |
| R8 | 20 / 23 | 3 / 516 | 3,343 / 3,573 | 7,373 / 124,071 |

SV 和 V 按各定义中的映射区间计，逐项读取文件中的标识符或表达式。RTLIL 沿用 [8a 的计数](../experiments/stage8a/tracking.py)，核对声明、实例引脚与驱动，检查源属性和 Q 位序。共享定义只查一次。两种口径不能相加推算资源或路径覆盖率。

[等宽错接](../experiments/stage88equiv/probes.py)先在独立副本重放正确前缀，再按两份 RTL 标出的驱动区间把 `mem_rd_data` 从共享 RAM 读口改接 CPU 写回。原件保持不变。SV、V 均在同一位置检出，预期 0、实见 8,192。拍号从 1 开始。

| 工程 | Xumi 文件与行 | SV / V 行 | 首差 |
| --- | --- | --- | --- |
| R6c | `DmaSoc.xum` 第 331 行 | 2,154 / 2,682 | 第 4 拍沿后 |
| N4b | `ConvDmaSoc.xum` 第 387 行 | 4,226 / 5,195 | 第 6 拍沿后 |

R8 用未改动的 RC2 Verilog-2001 和[两个外部故障](../experiments/r8/hardware/faults.py)。样本从 0 开始。GPIO 回读固定为低时，第 687 号样本 `fault` 置位。掩掉接收端第二帧时，软件仍报告完成，第 11,585 号样本 `uart_tx` 预期 0、实见 1。四次探针错接和两次外部故障单列，前缀对照单独执行。

## 从仓库根复测

[离线核对](../experiments/stage88equiv/review.py)读取[本次记录](../experiments/stage88equiv/results.json.gz)、独立交付对照和原工程归档。它检查程序身份、回放输入、轨迹、结构和故障首差。重新核对实际文件坐标或重新执行硬件须运行下方完整命令。

```sh
python3 -m experiments.stage88equiv.review
python3 -m unittest discover -s experiments/stage88equiv -t .
```

完整回放使用 Linux、Python 3.14、GNU time、Yosys 0.52、Icarus 12.0 和 vvp。按[发行构建入口](../experiments/stage88release/README.md#从仓库根复测)准备两份程序，将 `installed` 指向 RC2 解包程序，将 `build` 指向隔离构建目录。下面逐工程运行，使用新的输出目录。实跑三工程并行，耗时只用于安排回放，避免与严格计时同时运行。

```sh
set -eu
work=target/p88c-replay-new
trial="$build/B/target/x86_64-unknown-linux-gnu/release/xdl"
mkdir "$work"
ulimit -s 131072
python3 -m experiments.stage88equiv.emit "$installed" "$trial" "$work/exports"
python3 -m experiments.r6c.hardware --compiler "$installed" --core pipe --profile race \
    --jobs 4 --json "$work/r6c.json"
python3 -m experiments.n4b.hardware --compiler "$installed" --profile irq \
    --jobs 4 --json "$work/n4b.json"
python3 -m experiments.r8.hardware --compiler "$installed" --jobs 8 --json "$work/r8.json"
python3 -m experiments.r8.hardware.faults --compiler "$installed" --json "$work/faults.json"
python3 -m experiments.stage88equiv "$work" "$work/results.json.gz"
```
