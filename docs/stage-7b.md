# 7b　按实例检查时钟与接口预算

**XDL 0.6.0 可以从顶层主钟沿接线检查每个实例，并计算顶层单沿 I/O 预算。** Pair 的四个子实例共用一个 10 ns 主钟。只改板级预算，五份硬件定义全部复用。检查停在 L0 源码层，报告保留未约束端口和 `sta: "not_run"`。

## 查看 Pair 报告

在仓库根目录运行。需要 Rust 和 Cargo 构建，运行时只需编译器和显式列出的输入文件。

```sh
cargo build --release --locked
target/release/xumi examples/hierarchy/Pair.xum \
  --lib examples/hierarchy/Lane.xum --lib examples/counter/next.xum \
  --timing examples/timing/Pair.xumt --timing examples/timing/wide.xumt \
  --emit timing
```

[板文件](../examples/timing/Pair.xumt)给出时钟和两个端口的预算。[宽路文件](../examples/timing/wide.xumt)只约束 `Pair.wide`。命令输出 `xumi-timing-v1` JSON，时间统一为精确的纳秒字符串。

| 字段 | 默认 W = 8 的预期 |
| --- | --- |
| `clocks` | 只有 `clk`。周期 10 ns，上升沿 0 ns，下降沿 4 ns，来自板文件第 2 行 |
| `clock_bindings` | `Pair.narrow`、`Pair.narrow.counter`、`Pair.wide`、`Pair.wide.counter` 的 `root_port` 都是 `clk`。各项给出特化、调用点和端口声明。只有宽路 Lane 的 `sources` 含局部要求 |
| `io_budgets` | `en_a` 相对上升沿为 `1/5` 到 `11/10` ns。输出 `a` 的 8 位共用 `-3/10` 到 `8/5` ns。输出的 `terms` 保留走线、建立、保持和时钟偏斜六个分项 |
| `unconstrained_io` | 按端口声明顺序列出 `rst`、`en_b`、`b`。不能用零替代缺失预算 |
| `clock_relations`、`exceptions`、`sta` | `unverified`、空列表、`not_run`。未推断跨域关系、创建例外或检查物理路径 |

[预算公式与符号](timing.md#复杂约束怎样写得可复查)采用接收端时钟到达时间减 FPGA 时钟到达时间。正偏斜使接收时钟更晚到达。这里偏斜为零，输出最小值为 0.2 − 0.5 = −0.3 ns，最大值为 0.6 + 1 = 1.6 ns。负的最小预算本身不表示保持违例。

## 查出哪一路接错

以下命令只改一份临时文件，预期退出码为 1。

```sh
sed 's/10ns/20ns/' examples/timing/wide.xumt > target/wrong-wide.xumt
target/release/xumi examples/hierarchy/Pair.xum \
  --lib examples/hierarchy/Lane.xum --lib examples/counter/next.xum \
  --timing examples/timing/Pair.xumt --timing target/wrong-wide.xumt \
  --emit timing
```

`E_TIMING_CONFLICT` 指向 `wrong-wide.xumt:2:5`。要求 20 ns 的 `Pair.wide.clk` 来自 `Pair.xum:8:14` 调用的 `Lane$W$16`。实际 10 ns 主钟在 `Pair.xumt:2:5`。窄路仍接原来的主钟。若多处同时失配，按实例源码顺序深度优先报告首错。

- 顶层时钟输入才能创建主钟。多份顶层声明须波形相等，省略波形时沿用 [6c 的 50% 默认值](stage-6c.md)。没有主钟时，单纯的时钟输入列入 `unconstrained_clocks`。若有下游要求或 I/O 引用则报 `E_TIMING_TARGET`。
- 子模块的 `@period`、`timing clock`、`require hz(…) == frequency(…)` 以及外置要求都沿实际时钟连线回溯。只写周期或频率就只检查周期，沿用上游波形。显式写出上升和下降位置才同时检查波形。子模块的 `hz(W)` 按该实例的实参求值，报告给出操作数、频率和参数或常量的定义位置。
- `timing for Lane` 对每个可达 Lane 生效。`timing for Pair.wide.counter` 只匹配指定实例，即使它与别处共享同一份特化定义。每份外置文件含一个块，通过 `--timing` 选择。不存在的路径、未实例化的库模块、非时钟引脚都报 `E_TIMING_TARGET`。
- 单时钟层次沿用 [7a 边界](stage-7a.md#当前边界)。有需要时才沿层次展开，最多 65,536 条实例路径、累计 16 MiB 的路径名、65,536 条展开后的子实例约束。越界报 `E_LIMIT`。这些限额约束时序展开工作量，不能作为进程内存上限。
- 仅支持顶层完整数据端口、每端口单个参考沿。复位、时钟、方向不符和缺失参考钟不能作为有效预算。未支持子模块 I/O、逐位例外、DDR、派生钟、SDC/XDC 导出和器件 STA。触发沿、复位和仿真激励仍由电路及测试指定。

## 连续编辑和库接口

把第一条命令的 `--emit timing` 换成 `--session`，每次保存后送一行 `{"emit":"timing"}`。文件清单在启动时指定，每次请求重读内容。会话沿用 [7a 的请求格式](stage-7a.md#连续编辑)，成功时另给出 `timing_rebound`。

| 连续操作 | 预期行为 |
| --- | --- |
| 初次加载，然后原样再查 | 首次重建 5 份并检查时序。第二次重建 0 份，`timing_rebound` 为 `false` |
| 只将板文件的 `trace` 最大值从 0.6 ns 改为 0.7 ns | 复用全部硬件和 RTL，重新检查整份 Timing IR。最大输出预算更新为 1.7 ns |
| 把外置要求从 `Pair.wide` 移到 `Pair.narrow` | 复用全部硬件。旧路径不再带该来源，新路径带有该来源 |
| 改错实例周期，再恢复到上次成功输入 | 错误请求不发布快照。恢复后可复用之前的硬件和时序结果 |
| 改顶层使能或位宽 | 从原始工程分别修改，重建 1 或 3 份定义。两次都重查时序，位宽随特化更新 |

硬件缓存按 Xumi 路径、文本和依赖失效。修改内联约束也会使所属源文件失效。外置文件按路径和完整文本排序去重，调换加载次序不改变结果。当前只缓存最近成功的工程快照，单个外置文件变化后会重新绑定整个工程。所有输出模式都先检查显式约束。

**Rust 库调用有变更。** `Project::build_with_timing` 返回的 `Build` 通过 `build.timing` 和 `build.timing_json()` 提供工程时序。共享的 `definitions` 存放 `Arc<Definition>`，`build.root()` 返回 `&Definition`。原先经 `build.root().timing` 取时序的调用方需迁移。单模块 `xumi::compile_with_timing` 仍返回 `Compilation`。`Project::build_profiled` 另返回硬件和时序两个耗时。

## 验收结果

实现版本 `7e90c508a07e`。普通版 2,027,816 字节，Linux x86-64 静态 PIE 3,134,176 字节，比 0.5.0 静态版增加 115,792 字节。静态版无 `NEEDED` 和 `INTERP`，清空环境后可独立生成 Pair 报告。[双版本摘要和 SHA-256](measurements/stage-7b-acceptance.json)保留两个文件的身份，逐项结果一致，合并存放一份。

- [独立验收](../experiments/stage7b/oracle.py)每版 32/32。覆盖精确时间、符号、波形、同源、层次改名、参数、混用预算写法、错误路径与定位。三种板级输入下各跑 530 个独立预期样本，核对无约束、原板和非零偏斜时的 IR、SV、Verilog-2001 和解释器输出逐字相同。
- [会话验收](../experiments/stage7b/session.py)每版 12 步，分别核对时序、IR、SV、Verilog-2001，共 48 次冷热对照。覆盖换目标、冲突、硬件与约束同时改错、删除文件、恢复和改参。
- 129 项 Rust 测试、201 项 Python 单测通过。静态版重跑第 5 阶段至 7a 的主验收，含 6c 的 22 项和 7a 的 44 次会话对照。7a 的解释器和双格式 RTL 各通过 Pair 的 3,180 个样本与 64 路计数器的 66,131 个边沿。另跑 5、6a、6b 扩充集、时钟与边沿专项及外置 ORC 的 9 份图、930 个样本和 3 个故障。

## 性能基线

Linux 7.0.0-48-generic，Ryzen 9 7945HX，逻辑 CPU 13，静态 release。每种编辑交替冷热顺序各测 101 对。表中为 P50 / P95，单位 µs，分别取升序第 51、96 项。仅测这份三层小工程。

### 保存到报告或首错

[202 对端到端样本](measurements/stage-7b-latency.csv)从临时工作目录中写入变更前开始，包含写入和关闭、重读、输出传输及 Python 核对预算与绑定或错误码与两处坐标。冷侧包括进程启退，热侧用常驻 JSONL 会话。未做 `fsync`。恢复原文件、预热和冷热完整结果互比在计时外。

| 编辑 | 每次启动 CLI | 常驻会话 |
| --- | ---: | ---: |
| 走线最大值改为 0.7 ns，核对报告 | 3164.217 / 3842.332 | 447.214 / 562.238 |
| 宽路改为 20 ns，核对冲突 | 2731.761 / 3600.331 | 280.713 / 379.066 |

[独立进程峰值](measurements/stage-7b-peaks.csv)另用 GNU time 各测一次。一次 CLI 报告和连续两次原样查询的会话均为 2,116 KiB。两次会话结果与冷报告相同。数值含程序加载，无法估计缓存净占用或长会话峰值。

### 进程内构建

[505 对样本](measurements/stage-7b-timing.csv)从内存中的完整输入到返回已检查工程。冷侧新建 Project，热侧从同一原始快照开始。硬件段包含索引和复用检查，时序段含外置输入规范化、缓存查询及必要的解析、绑定和检查。总耗时另含发布快照等开销。各列分位数单独计算。

| 编辑 | 热重建 / 重绑 | 冷总计 | 热总计 | 热硬件 | 热时序 |
| --- | --- | ---: | ---: | ---: | ---: |
| 原样 | 0 / 否 | 53.549 / 62.987 | 3.646 / 4.578 | 2.454 / 3.226 | 0.101 / 0.140 |
| 走线最大值 0.6 → 0.7 ns | 0 / 是 | 51.776 / 56.605 | 20.748 / 21.741 | 2.605 / 2.855 | 16.991 / 17.733 |
| 宽路要求补上显式波形 | 0 / 是 | 53.098 / 57.016 | 21.800 / 22.862 | 2.655 / 2.845 | 18.014 / 18.895 |
| 反转顶层窄路使能 | 1 / 是 | 48.310 / 50.413 | 30.917 / 32.020 | 13.185 / 14.297 | 16.761 / 17.282 |
| 20 ns 冲突后恢复原样 | 0 / 否 | 46.156 / 47.699 | 3.377 / 3.707 | 2.144 / 2.355 | 0.100 / 0.130 |

失败单列，返回宽路冲突的冷侧为 60.283 / 64.610 µs，热侧 24.566 / 26.149 µs。只改板级预算或实例要求时，热构建的大部分时间用于整份时序重查。这里不计磁盘、进程启动、导出、仿真和综合。[计时程序](../examples/measure_timing.rs)在计时外逐次核对共享对象身份、IR、报告、两种 RTL 与诊断。

另复测 [7a 的四种无约束编辑](measurements/stage-7b-project.csv)，共 404 对。原样、改使能、改位宽、改叶逻辑仍分别重建 0、1、3、5 份。热构建含 SV 的中位数依次为 3.106、19.166、26.489、41.306 µs。7b 新增了 0.5.0 无法接受的时序输入，未据此计算跨版本加速比。

## 复现命令

用 Rust 1.93.1、Python 3.14.4 标准库。下方第一组命令验证 7b。早期阶段的回归另需 Icarus 12.0、Yosys 0.52 和 [LLVM 21.1.8](../experiments/orc/README.md)，入口见[仓库指南](../AGENTS.md#当前入口)。

```sh
cargo fmt --check
cargo clippy --locked --all-targets -- -D warnings
cargo test --locked --all-targets
cargo build --locked --release
python3 -m unittest discover -s experiments/stage7b -t .
python3 -m experiments.stage7b --compiler target/release/xumi --json target/7b-release.json
```

静态版及计时示例在 Linux x86-64 上构建。CPU 编号按本机可用核心调整。延迟测试使用 `ad656e2d5bcb` 的[脚本](../experiments/stage7b/latency.py)。

```sh
RUSTFLAGS="-C target-feature=+crt-static" cargo build --locked --release \
  --target x86_64-unknown-linux-gnu --bin xumi --example measure_timing --example measure_project
out=target/stage7b
mkdir -p "$out"
dir=target/x86_64-unknown-linux-gnu/release
bin="$dir/xumi"
python3 -m experiments.stage7b --compiler "$bin" --json "$out/static.json"
taskset -c 13 "$dir/examples/measure_timing" > "$out/timing.csv"
taskset -c 13 "$dir/examples/measure_project" > "$out/project.csv"
taskset -c 13 python3 -m experiments.stage7b.latency --compiler "$bin" --csv "$out/latency.csv"
```

复测峰值时沿用上面的变量。GNU time 的 `%M` 按 KiB 输出。

```sh
set -- examples/hierarchy/Pair.xum --lib examples/hierarchy/Lane.xum \
  --lib examples/counter/next.xum --timing examples/timing/Pair.xumt --timing examples/timing/wide.xumt
env -i PATH= /usr/bin/time -f 'cli,%M' "$bin" "$@" --emit timing > "$out/report.json"
printf '%s\n' '{"emit":"timing"}' '{"emit":"timing"}' | \
  env -i PATH= /usr/bin/time -f 'session,%M' "$bin" "$@" --session > "$out/replies.jsonl"
```
