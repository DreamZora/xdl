# 90c　从编辑器里的首错回到波形和源码

**Capture 的门限从包含等号改成严格大于，第 2 拍沿后的 `ready_in` 首先暴露差异。** 同一组未保存编辑经 LSP、V1、独立工程构建和 Icarus 回放核对。修复后首次完整的 1,034 拍解释执行及 Verilog 波形均符合独立预期。撤回改动后，输入、锁、硬件产物和采样结果都恢复。计时另见[常驻编辑和空闲成本](stage-90resident.md)，该组在原工程上用前 9 拍判定首次正确执行。

本组沿用 [86a 多包 Capture](stage-86projects.md) 和[独立队列模型](../experiments/stage86projects/__init__.py)。在临时副本把已有的记录拼接移到一个[根工程本地模块](../experiments/stage90debug/__init__.py)，以便改名时保留两个依赖包的锁保护。生产工具、原工程和原锁未改。实际程序为 RC2 静态版 `d3f70c13`。验证代码 `eabc6b6f`、`df8d19b8`，[实测记录](../experiments/stage90debug/results.json)和[离线复算](../experiments/stage90debug/test_report.py)为 `c37bca82`。

## 走完一次编辑

[标准输入输出客户端](../experiments/stage90debug/editor.py)在一个 `persistent` 服务里核对每份通知的 URI、文档版本和诊断。工程中依旧有两套私有库目录、ROM 镜像和外置时序约束。

1. 首次检查进程故意只发一截 JSON 就退出。收到 `E_EDITOR_CHECK`，重发同一内容由实际编译器成功检查。接着暂时移走 `Threshold.xdl`，`E_IO` 指向库索引第 2 行的文件名，关联缺失 URI，定义跳转拒绝。放回原文件，旧诊断清空，跳转回第 1 行的声明。该文件受锁保护，改名准备收到 `E_LOCK`。
2. 在本地 `Pack.xdl` 插入注释并打乱一行空格。之前准备的改名返回 `-32801`。只选中赋值行内的一段，格式化编辑限于该行，注释和其他行原样保留。重试返回空编辑。重新准备后，`Capture.xdl` 版本 4 和 `Pack.xdl` 版本 3 同时收到改名为 `Encode` 的编辑。逐个通知服务时，中间版本有一次 `E_MODULE`。两份文档都更新后诊断清空，定义跳转与 netmap 均指向第 2 行的 `Encode`。按原预期重放，改名前后采样完全相同。
3. 保留输入和源码，换用严格大于的独立预期。V1 的 `E_MISMATCH` 返回采样号、相位、信号、输入、预期和实际值。主位置指向 `Capture.xdl` 第 17 行驱动 `ready_in` 的 `can_take`，关联激励第 2 行。沿[静态依赖](stage-12b.md)查到比较器，结合实际波形核对。
4. 先把比较写成 `>= missing`。LSP 和独立 V1 同报 `E_NAME`，实例为 `Capture.filter.compare`。主位置覆盖叶文件第 2 行第 27 至 33 列的 `missing`，关联 `Measure.xdl` 第 10 行的实例名 `compare`。LSP 零起点 UTF-16 区间分别为 `[26,33)` 和 `[13,20)`。故障期间跳转拒绝。
5. 修好为 `> limit`，收到空诊断后立即用同一整份激励重放。临时保存时旧锁拒绝该依赖修改，仅在隔离副本显式更新锁后做带锁复核。最后切回原比较和两份改名前的文档，重新跳转、构建与回放。

## 怎样判断是哪一拍

第 1 拍复位后，样本和门限均为 0，旧版和修复版的组合 `hit` 已分别为 1 和 0。此时 `valid_in=0`，没有有效交付。第 2 拍有有效输入，量程 1、样本 32、门限 32、下游未就绪。两版沿前均可接受，沿后序号均为 1。

| 比较条件 | 沿前 hit | 沿前 full | 沿后 full | 沿后 ready_in | 沿后 valid_out | 沿后 record_out |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 原版 `>=` | 1 | 0 | 1 | 0 | 1 | 288 |
| 修复 `>` | 0 | 0 | 0 | 1 | 0 | 0 |

从沿后 `ready_in` 反查，经过 `can_take` 有两条相关路径。一条直接看沿后的 `filter.hit`，另一条经 `pending.buf.full` 的更新回到沿前的 `filter.hit`。追踪保留静态候选，在存储读口和本拍历史边界停止。两条路径均落在 `measure/lib/signal/Threshold.xdl` 第 2 行，从第 24 列开始。原版运算符的右开端点为 26，修复后为 25。对应 Verilog 第 6 行的表达式区间由 `[18,35)` 变为 `[18,34)`，列号均从 1 起算。

[核对程序](../experiments/stage90debug/snapshot.py)把打开的文档作为 V1 overlays，另将同一份文本写入隔离副本，以全新进程对照完整回复。成功时核对 8 份源码摘要、来源图、硬件 IR、双 RTL 和时序报告，调用 `--verify-map` 与 `--verify-v` 后才对照波形。改名、修复、切回时均拒绝上一版 netmap。只在末尾加注释且 Verilog 完全相同也报 `E_STALE_MAP`。另测映射正确但实体 Verilog 被改的 `E_STALE_RTL` 及缺源的 `E_IO`。

[波形读取器](../experiments/stage90debug/wave.py)用 netmap 的实例和信号拼写找到 Icarus VCD 中的声明，核对位宽、时钟和稳定值。原版、改名、修复、切回各核对 1,034 拍、2,067 个采样点，覆盖时钟、五个输入、四个输出、比较器两输入和命中信号、缓冲满标志。首个复位沿前没有独立状态预期，跳过该相位。保存规范化采样摘要和关键值，不留带运行时间戳的原始 VCD。本试验限于此测试台、单钟同步设计和 Verilog 输出。没有新增 LSP 调试接口，未测综合后波形、器件时序或真人调试时间。

## 从仓库根复测

离线 5 项测试需 Python 3.11+。完整实跑使用 Linux、Python 3.14.4、Icarus 12.0、vvp 与解包的 RC2。非标准安装可另传 `--ivl-dir` 指定 Icarus 后端目录。去掉 `--check` 输出另一份实测记录。

```sh
python3 -m unittest discover -s experiments/stage90debug -t .
python3 -m experiments.stage90debug --compiler target/p83build/one/dist/kit/xdl --check
```
