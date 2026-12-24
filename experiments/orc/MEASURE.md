# 三条仿真路径的冷启动、复用和改动重编译

[测量程序](measure.py)针对使用命令行得到整条可核对轨迹的工作流。使用 [ORC 实验](README.md)所需的 Linux x86-64、Python 和 LLVM，另需 GNU `/usr/bin/time`、Icarus 的 `iverilog` 与 `vvp`。从仓库根执行，绑定 CPU 时选本机允许的逻辑核。

```sh
cargo build --release --locked
python3 -m unittest experiments.orc.test_measure
python3 -m experiments.orc.measure --compiler target/release/xdl --rounds 1 --repeats 1 2 --csv /tmp/smoke.csv
taskset -c 13 python3 -m experiments.orc.measure --compiler target/release/xdl --csv /tmp/replay.csv
```

默认每档 7 轮。按电路和长度分组，组内每轮用种子 42 的伪随机序列打乱三条路径顺序。终端显示编译器路径、SHA-256 和各列中位数，CSV 保留全部逐轮数据。每轮每条路径使用独立目录，不清操作系统页缓存。退出码异常、超时、输出不符、缺行、多行、缺少结束记录或编译器摘要改变均中断汇总。

## 各路径观察同一组输出

独立预期来自 [6a 清单与摘要](../stage6a/oracle.py)。每次先送最初两条，等父进程核对成功，再向**同一进程、同一个模型**连续送完整轨迹 1、16 或 256 遍。各档单独冷启动。复用段的样本数不含前两条。

| 电路 | 复用段样本数 | 编辑后另编译并检查前两条 |
| --- | --- | --- |
| Counter，W=4 | 96、1,536、24,576 | 输出加一，按 4 位回绕 |
| Adder，W=65 | 50、800、12,800 | 进位取反 |
| Fifo2，W=8 | 192、3,072、49,152 | 无有效数据时输出 1 |

三条路径只接收输入。父进程逐字节核对统一的 JSONL 输出，含样本序号、沿前、沿后、结束记录。结束记录的 `checked=0` 表示模型自身没拿到预期。组合电路和有状态电路首拍的沿前值为空。每次重放都重新施加第一拍同步复位，保留复位沿前观测。特别是 Fifo2 要用前一组末尾的队列状态和当前 `ready_out` 计算 `ready_in`。第二组完整重放开头，队列满且下游暂停，沿前应见 `ready_in=0`、`valid_out=1`、`data_out=168`，沿后清空。编辑后第一条结果必须变化，若沿用旧模型会立刻失败。

- `interpreter` 启动 `xdl --sim -`，从标准输入读 JSONL。
- `orc` 用同一编译器生成 IR，启动 Python，调用 LLVM ORC 编译，逐条读取 JSONL 并调用本机函数。
- `rtl` 生成 SystemVerilog，先用 `iverilog -g2012 -tnull` 单独解析，再编译测试台并启动 `vvp`，读取打包的二进制数字串。测试台在上升沿前后各等待稳定，X/Z 不能匹配二态数值。本项只计一种 RTL，双格式正确性另验。

## 如何读数

- `cold_ms` 从发起工具调用前计到核对第二条输出。包括前端、后端构建、启动和第一次交互，排除源文件、测试台、输入与独立预期的事先准备。
- `reuse_ms` 从该时刻到复用段输出与结束记录全部核对完成。包括传输、序列化、进程清理和父进程比较。`total_ms` 为两段之和。
- `edit_ms` 在同一路径改写源文件后重新计到第二条输出。每次完整重编译，不开启增量缓存。
- `peak_kib` 和 `edit_peak_kib` 分别取原版和改动版各个工具调用的 GNU time `%M` 最大值。它反映单进程峰值，不含父进程准备的激励和预期，也不代表进程树的并发内存总量。工具调用的计时包装开销计入墙钟时间。

这组数据包含输入编码差异、Python 逐拍调用及 LLVM 动态库加载。它不能单独推算 JIT 内核吞吐或 Rust 内嵌后的收益。按[路线图](../../docs/roadmap.md#两项可并行的评估)分负载核对 `total_ms` 和逐轮波动，结果全部正确且连续两个长度档稳定胜出才考虑切换。脚本不会自动切换引擎。
