# 一次改动到独立检查通过

[定点乘加](../README.md)的每次成功请求必须用同一份 SystemVerilog 测试台核对全部 256 步。先安装各语言前置依赖和 GNU time、timeout、Icarus，避免其他计时和大型构建，选两个不同物理核心。以空输出目录运行。先加 `--pilot` 可核对一组冷启动和两对参数变化；试跑不能合并进正式样本。

```sh
taskset -c 10,12 python3 -m experiments.stage94.measure target/stage94/window
python3 -m experiments.stage94.measure.summary target/stage94/window/samples.csv
```

- 顺序执行，每轮轮换语言起点，不并发。JVM 的 `ActiveProcessorCount`、firtool 的线程数及 Veryl 的 `RAYON_NUM_THREADS` 均为 2。记录逻辑核亲和性所用的命令和 1 分钟负载，固定核不意味着隔离系统后台任务。
- **7 组全量构建**。同一 mac1 参数，依次从原文构建、交换乘数顺序、将端口 xa 改名 lhs、在乘法表达式引用未定义的 missing_input、恢复原文。每种编辑从原文生成。公有端口改名同步改具名测试台连接。Scala 每次从空类目录编译，随后新 JVM 展开。Veryl 和 XDL 用新进程生成，依赖已安装，不清系统页缓存。
- **每语言一条首次请求、101 组交错改参**。Scala 复用编译过的两份类及常驻 JVM，Chisel 仍调用外部 firtool。XDL、Veryl 使用 CLI，每次重启进程。先对 mac1 预热，再以 mac0、mac1 为一组交错运行。每一档分别汇总。该比较针对已实现的机械用法，未覆盖 XDL V1 常驻、sbt 增量编译或 IDE。
- **指标**。在保存源码、参数或准备请求后启动计时，`generate_us` 截至拿到 SV 或首次读到含出错名称的诊断行。诊断另须非零退出且未产生新输出。成功时 `compile_us`、`run_us` 分别到 Icarus 编译及 vvp 测试结束。`checked_us` 自计时开始至完整轨迹验收。包括子进程启动、GNU time 和编排成本。峰值为生成阶段子进程的最大 RSS，常驻 JVM 从 /proc 读累计 VmHWM。峰值不累加、不含整个工具链的同时驻留量。
- 试题、提示、样本量、文档权限没有按人因试验随机化。以上样本均为机械重放，不能估计 AI 或人类的修改效率。

## 复测开发版的冷启动与热改参

上面的命令默认使用第 94 阶段的旧编译器。复测[开发版全量构建](../../../docs/measurements/hdl-review/edits.csv)和[常驻改参](../../../docs/measurements/hdl-review/warm.csv)时，两个窗口都显式传入同一个开发版程序，保留[原题库根](../xdl/README.md)；乘加本身不导入库。从仓库根运行，两个输出目录须尚不存在。

```sh
cargo build --release --locked --bin xdl
taskset -c 10,12 python3 -m experiments.stage94.measure target/stage94/edits \
  --compiler target/release/xdl
python3 -m experiments.stage94.measure.summary target/stage94/edits/samples.csv
taskset -c 10,12 python3 -m experiments.stage94.measure target/stage94/warm \
  --compiler target/release/xdl --resident
python3 -m experiments.stage94.measure.summary target/stage94/warm/warm.csv
```

第二个窗口（`--resident`）先把 Scala 编入空类目录，编译不计入改参。五个入口各发一次 `mac1` 预热，单列为 `first`。常驻进程在首次计时前就已发起，首请求不代表完整冷启动。之后每轮交替请求 `mac0` 和 `mac1`（位宽、右移量、流水级数分别为 5/2/1 和 9/4/2），每轮循环更换首个入口。两档各 101 次，分别取中位数和第 96 小值作 P95，不含预热。加 `--pilot` 可单独试跑两轮。

| CSV 中的 `lang` | 每次请求的生成路径 |
| --- | --- |
| `xdl-v1` | 同一个 `xdl --session-v1` 接收完整请求。计时包含发送、接收、JSON 解码和写入 `mac.sv`；`rebuilt`、`reused` 直接记录返回的特化列表 |
| `chisel`、`spinal` | 各复用一个 JVM。Chisel 仍为每次请求调用 firtool |
| `xdl`、`veryl` | 每次新启 CLI 作对照。Veryl 0.23.0 使用 `veryl build`，未测常驻入口 |

每次都先移除旧 SV，再沿用上面的 Icarus 256 步检查。计时外逐对比较 XDL 两条路径的 SV 字节。归档的 1,015 条请求中，XDL V1 首次及其后 202 次均报告重建 `Trial`，没有复用已展开的顶层；203 对 SV 全部相同。

## 从归档数据生成三语 README 的图表

在仓库根目录用 Python 3.10+ 标准库运行，无需重新计时：

```sh
python3 -m experiments.stage94.measure.charts docs/measurements/hdl-2026-12-30
```

[绘图脚本](charts.py)从该目录的 `warm.csv` 取 9 位改参的 101 轮中位数，生成 `mac.svg`。两列同为 0～24 ms，右列已经包含左列的生成时间。五路仲裁的 `arbiter.svg` 用 `stream.json` 中的标准库实现和[原题](../../../docs/measurements/stage-94/baseline.json)四份实现，分列逻辑单元数和三个种子中最慢的同域建立路径。两图均从零起画，绿色标出各列最小值。换用另一轮数据时先核对[报告](../../../docs/hdl-comparison-2026-12-30.md)中的版本、原题结果和测试条件，再更新对应图表、替代文字及链接。
