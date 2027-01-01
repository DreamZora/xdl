# 从换激励到摊平 JIT 编译成本

基线 `b9e43c1a`。在同一冻结源码上构建默认解释器、带 LLVM 的解释器、显式 ORC。旧版默认程序另列回归。独立题见[预登记](hold/README.md)。本项评估引擎选择，不改变语言、引擎默认值和硬件输出。

## 预先固定的工作负载

- 复用[第 100 阶段](../stage100/orc/README.md)乘加 `mac1` 和移位队列 `fifo2`，增加等价握手的 RAM 队列及双域事件桥。前两者可选 ORC。后两者必须明确拒绝、显式重试，不能把解释结果当 ORC。分别核对有效位、占用数、沿前和沿后，事件按两个日历含停钟和同时沿。长输入循环完整分段，保留复位沿前的上段末状态。
- [32 路独立使能的历史窗](design/history.xum)有 1,024 个共享同一叶定义的单比特子实例。各路每接受 32 项依次移出，沿前后旧值由各路的独立队列预期，全体复位清零，穿插逐路停顿。首段以单热点穿过各级，交换相邻输入和颠倒输入位序都须有首差。该受控压力电路不代表完整系统。
- 每项首次两步后交替换为两步、256、8,192、16,384 步。完整回包逐字节对照独立预期并确认计划命中。第 1,025 步翻转一个预期位，后跟坏行；首错、1,024 步前缀和重试成功缺一不可。另按第 100 阶段复查未知值、超宽、存储和多钟等引擎边界。

## 取样与判定

- Linux 固定同一物理核心，两窗分别取数。普通、LLVM 解释、ORC 的六种顺序轮换，旧版默认程序交错首尾；不支持 ORC 的两题则轮换三种解释器入口。每窗每题 102 轮新进程短测，前 12 轮走完整序列。千实例的冷 JIT 是昂贵项，每窗仅开 12 轮，每轮做 9 次常驻两步复用，短请求共 108 次。首个源码请求另列启动开销，首次两步含建模和 JIT。正式样本保留墙钟、进程 CPU、调度等待与峰值内存；预检不入统计。
- 对照同修订默认解释、LLVM 解释与 ORC。按[引擎规则](../stage7d/ENGINE.md)，复用墙钟和进程 CPU 的配对中位收益都要超过对应基线的三倍中位绝对偏差除以中位数，连续两档且两窗重现才列出可靠区间。中位数、最近秩 P95、峰值分列。以冷构建差额除以每次复用节省，向上取整得估算复用次数；没有正节省则无估计交点。千实例另在各窗逐笔实测多次长请求的累计耗时，检查何时抵销首编，直到连续三次领先两个解释器或 128 次为止。长测不能替代短交互或推出自动切换策略。
- 内核在独立 Rust 调用进程里对最长输入每窗 12 轮。复用不可变计划、输入与 ORC 已打包值，重置每次状态，分别记首次初始化、打包、执行与采集。逐项核对预期，检查和编码不计入纯执行。此入口与每次从文件重读激励的 V1 分开报告。

## 构建与复测

以下命令复测更名前的历史结果。请先用 `git worktree add --detach .worktrees/replay/111-7eaade15 7eaade15` 检出迁移前的脚本与输入，在该独立目录中按原修订执行。

从仓库根运行。Python 3.11+、Linux `/proc`、Rust 离线依赖、LLVM 21 和 `taskset`。下例从各自冻结的源码构建。每个输出目录须尚不存在。使用一颗空闲的物理核心；不要与大型构建并行。第一次 `check` 只走一轮完整序列，验证数据和诊断，不能并入正式测量。

```sh
set -eu
d="$PWD/target/stage111-rerun"
mkdir -p "$d"
git archive b9e43c1a Cargo.toml Cargo.lock build.rs src examples | tar -x -C "$d"
cargo build --manifest-path "$d/Cargo.toml" --locked --release --bin xdl
LLVM_CONFIG=llvm-config-21 sh experiments/stage111/kernel/build.sh b2a5c61f "$d/candidate"
old="$d/target/release/xdl"
python3 -m experiments.stage111.lanes "$d/candidate/plain/xdl"
python3 -m experiments.stage111 check "$old" "$d/candidate" "$d/check"
taskset -c 10 python3 -m experiments.stage111 measure "$old" "$d/candidate" "$d/data"
python3 -m experiments.stage111 report "$d/data"
```

离线复算：`python3 -m experiments.stage111 report docs/measurements/stage-111`。逐次 V1 请求见 `v1.csv`，独立累计实测见 `cumulative.csv`，内核见 `kernel.csv`。除 `peak_kib`、结点数、轮次外，时间均为纳秒。`launch` 是到建立子进程管道的时间；`wall` 是写入请求到完整收包（含尚未完成的进程启动）；`cold` 汇总启动、源码和首次两步，不含调用方离线核对。内核各项边界见[探针](kernel/README.md)。

## 乘加尾延迟专项复核

完整序列每窗 12 轮，P95 等于最大值。普通构建相对旧版在乘加 8,192 拍、16,384 拍和故障恢复三项两窗均越过 5% 与旧版波动带中的较高值。保留原结果，另在两窗各测 102 次完整序列。两份同一旧程序与新版按六种顺序轮换，取各组第 97 小值作 P95，同时保留墙钟、进程 CPU、等待与峰值。三项分别对照两个旧版，不替换样本。

```sh
taskset -c 10 python3 -m experiments.stage111.mac "$old" "$d/candidate/plain/xdl" "$d/mac"
python3 -m experiments.stage111.mac docs/measurements/stage-111/mac
```
