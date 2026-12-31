# 7a · 多文件工程与增量编译

**Rust 0.5.0 已通过单时钟层次验收。** 同一模块使用相同实参时共享一份检查结果和 RTL 定义。每处调用保留独立接线、源码位置和寄存器状态。可以在一个进程中连续编译，修改后仿真从初始状态重新开始。

7a 之后，Rust 增加了[实例输出前向引用与组合环诊断](syntax.md#rust-跨实例接线)。下文保留 7a 的验收范围。

## 从 Pair 开始

[Pair](../examples/hierarchy/Pair.xum) 调用两次 [Lane](../examples/hierarchy/Lane.xum)，各自再调用一个 [Counter](../examples/counter/next.xum)。默认窄路为 8 位、宽路为 16 位。以下命令从仓库根目录运行。

```sh
cargo build --release --locked
pair() {
    target/release/xumi examples/hierarchy/Pair.xum \
        --lib examples/hierarchy/Lane.xum --lib examples/counter/next.xum "$@"
}
pair --emit sv -o target/Pair.sv
pair --emit v -o target/Pair.v
pair --emit ir -o target/Pair.json
pair --emit signature -P W=32
printf '%s\n' '{"inputs":{"rst":1,"en_a":0,"en_b":0}}' \
    '{"inputs":{"rst":0,"en_a":1,"en_b":0},"expect":{"a":1,"b":0}}' | pair --sim -
```

`pair` 是本页示例定义的 shell 函数。最后两拍先同步复位，再仅使能窄路。第二拍沿前两路都为 0，沿后 `a=1`、`b=0`。需要显式指定时钟电平时用 [`--events`](stage-6b.md)。不提供 `--lib` 时 `--emit ir` 仍是单模块 `xumi-ir-v1`。

- 每个文件定义一个模块。顶层由首个源文件指定，`--lib` 可重复，按声明名查找。所有文件都检查模块名和重名，完整的主体检查只对实际可达的模块进行。未提供的库不会从目录自动补入。
- [模块语法](modules.md#语言和硬件边界)沿用 `where`、`inst` 和 `实例.输出`。参数右侧在调用者中求值，未指定项采用子模块默认值，`-P` 只作用于顶层。端口按名称检查。数据类型和位宽必须匹配，时钟和复位必须直接接到所属域的控制输入。组合实例可以出现在组合逻辑或同步块中。
- 使用 `pair -P W=33` 可复现冲突。窄路合法，宽路需要 66 位。编译器报告 `Lane.xum:3:3` 的 `E_CONSTRAINT`，列出 `W <= 64`、`66 <= 64`、实例路径 `Pair.wide` 及调用处 `Pair.xum:8:14`。改为 32 后宽路为 64 位。
- [项目 IR](../src/dump/project.rs) 使用 `xumi-project-v1`。沿 `definitions.Pair.instances.wide.definition` 找到 `Lane$W$16`，再沿 `counter` 找到 `Counter$W$16`。控制线、数据输入节点、输出和调用位置在各实例上，节点编号只在当前定义内有效。单独的 `--emit signature` 导出顶层的参数、约束、端口和时钟信息。
- 两种 RTL 都先生成被调用模块，再生成调用者。顶层使用原名，子模块按声明顺序把参数名和值写入符号。实例 `wide` 的输出 `wide.data` 对应本地连线 `wide$data`。模块头和调用点保留[源码注释](rtl-readability.md)。

## 连续编辑

在同一进程中，每行发送一个 JSON 对象，每行收到一条结果。下面的第三次请求修改顶层参数。

```sh
printf '%s\n' '{}' '{}' '{"params":{"W":16}}' | pair --session
```

| 请求 | 重建定义 | 复用定义 |
| --- | --- | --- |
| 第一次 | Pair 和两组 Lane、Counter | 无 |
| 原样再编译 | 无 | 5 份 |
| W 改为 16 | Pair、32 位 Lane 和 Counter | 16 位 Lane 和 Counter 从宽路移到窄路 |

[会话](../src/session.rs)的启动参数只接受源文件、库和显式时序文件。每次请求都重新读取这些文件。`params` 为完整的自然数参数覆盖表，省略时恢复源码默认值。`emit` 默认为 `check`，还可选 `sv`、`rtl`、`v`、`ir`、`signature` 或单模块的 `timing`。RTL 可选 `"no_source_comments":true`。成功返回 `ok`、`top`、`rebuilt`、`reused`，导出产物位于同名字段。错误返回 `ok=false` 和 `error`，修复后可继续请求。任一请求失败，整个进程在输入结束时返回 1。

Rust 调用方可直接使用 [Project::build](../src/project.rs)。传入完整的路径到文本映射、顶层文件路径和参数表。删除映射中的文件等同于删除源文件。[失效与恢复测试](../tests/project_cache.rs)也覆盖了切换顶层和已返回快照的独立性。

1. 按路径和完整文本复用解析结果，按模块与实际参数复用特化。移动文件、只改注释或行号都使对应定义和所有传递调用者失效。未受影响的兄弟定义仍可用。只保留上次检查成功的可达定义。
2. 检查失败时保留此前快照，不发布部分结果。成功后按符号、格式、注释和仿真模式缓存 RTL。切换顶层需要改变模块名时，仍可复用匹配的检查结果。导出发生在检查之后，导出目标不支持时，已通过检查的定义仍可供下次使用。
3. [仿真模型](../src/sim/hierarchy.rs)按调用路径展开，同一份特化的各次调用独立分配状态。所有寄存器在同一沿采旧值再一起更新。可以用 `Build::simulation_design()` 构造模型，分别创建解释器。会话只缓存编译结果，不保存模拟状态或跨进程磁盘缓存。

### 当前边界

- 7a 当时仅支持组合和单域同步层次。后续 [N1b.1](stage-n1b1.md) 已增加同钟同沿、极性一致的直接异步复位。无复位与直接异步复位的时序电路使用显式事件。`--sim` 仍要求同步复位且第一拍复位。多域、双沿、锁存、`async_sync` 和异步数据入口的层次连接继续拒绝。
- 为避免层次展开时内存随调用深度成倍增长，仿真前估算完整实例、节点和信号总数，上限 1,048,576 条，名称存储估算上限 64 MiB。超过上限报 `E_TARGET`。这些限制针对当前仿真模型，层次 RTL 仍按共享定义输出。
- 顶层可检查已有 [L0 主钟约束](stage-6c.md)。0.5.0 不沿层次传播主钟，子模块的时序声明与层次工程的 `--emit timing` 均报 `E_TIMING_UNSUPPORTED`。0.6.0 已支持[约束随实例绑定和板级接口预算](stage-7b.md)。

## 验收结果

候选修订 `0c4bfb3cd174`，Rust 1.93.1、Python 3.14.4、Linux x86-64、Icarus 12.0、Yosys 0.52。普通版和静态版各通过 [25 项验收](measurements/stage-7a-acceptance.csv)，逐项结果一致。以下每条路径独立核对同一组[参考数据](../experiments/stage7a/oracle.py)。

| 检查 | 结果 |
| --- | --- |
| Pair | 解释器、SV 和 Verilog-2001 各通过 3,180 个样本。原四个快照共 2,120 个，依次为 W=4、W=8、叶计数器改加 2、恢复 W=4。另有反转窄路使能和改 W=16 两个快照，各 530 个样本 |
| 接错使能 | 三条路径均在第 2 拍沿后首次发现 `a` 期望 1、实际 0。解释器定位至 `Pair.xum:9:26` 的输出名 `data` |
| Bank | 8 位与 16 位计数器各 32 路，共用两份子定义。三条路径各运行 66,131 个时钟沿，覆盖单路、逐路、交错使能、暂停、回绕和复位。解释器逐拍检查 64 路。RTL 测试台在连续 65,535 拍的长计数段只于边界核对结果 |
| 增量编辑 | [44 次冷热对照](../experiments/stage7a/session.py)核对 IR、两种 RTL、签名、注释开关和诊断。覆盖移动源行、删文件、错误引用、约束失败和修复。另测 256 层调用、循环引用和超宽运算的来源定位 |

两种 RTL 分别单独解析，再由 Icarus 加载测试台。Yosys 在 `hierarchy` 和 `proc` 后检查端口及实例连接，随后运行 `synth -noabc` 和 `check -assert`。未重放综合后网表。

- 格式和 Clippy 通过。Rust `--all-targets` 共 109 项，含计时示例单测。Python 的语法、第五阶段、6a、6b、6c、7a、ORC 和代理重放共 186 项通过。
- 同一静态版通过第五阶段 52 项，6a 和两种 RTL 各复查 36 组、3,746 个共同样本和 190 个嵌套位宽样本。6b 通过 38 项，另重放 26,718 个事件，其中 26,640 个有独立数值预期。6c 通过 22 项。LLVM 21.1.8 外置 ORC 通过 9 个单模块配置、930 个样本和 3 个故障。
- 静态 PIE 为 3,018,384 字节，较 0.4.0 增加 308,696 字节（11.39%）。`readelf -l -d` 无 `INTERP` 或 `NEEDED`。清空环境后可独立运行 Pair 会话、IR 导出与短测。静态版 SHA-256 为 `497c6c2e2b3d3e8a1159109bb1ef490b09bb3f59fe19bdd02632f5f4f118957a`，普通版为 `5ef82a9be850a92882a02a142f12da5f69714f517a25b106c8a0ffbd622eba78`。

## 性能基线

Ryzen 9 7945HX，逻辑 CPU 13，静态 release。[计时程序](../examples/measure_project.rs)按场景各测 101 对，交替决定冷热构建顺序，每次计时前恢复 W=8 的原始快照。冷侧新建 Project，热侧复用同一个 Project。计时从内存中的源文件快照到返回已检查工程，再到生成带注释的 SV 字符串。表内为 P50 / P95，单位 µs，P95 取排序第 96 项。

| 编辑 | 重建数 | 冷构建 | 热构建 | 冷构建含 SV | 热构建含 SV |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原样 | 0/5 | 31.590 / 39.574 | 3.306 / 3.997 | 50.685 / 61.536 | 3.747 / 4.508 |
| 反转窄路使能 | 1/5 | 28.233 / 38.272 | 14.427 / 19.166 | 46.528 / 62.026 | 19.497 / 24.977 |
| W 从 8 改为 16 | 3/5 | 28.875 / 34.104 | 15.499 / 20.889 | 46.477 / 52.358 | 26.750 / 33.533 |
| 共享叶改加 2 | 5/5 | 27.722 / 32.261 | 24.706 / 27.071 | 45.586 / 52.629 | 42.209 / 46.457 |

[404 对样本](measurements/stage-7a-project.csv)在计时外逐次对照定义集合、签名、IR 和两种 RTL。只改顶层使能可复用四份子定义，改共享计数器会使所有调用者失效。即使全部重建，原样的源文件仍可复用语法树。这里不计进程启动、文件读取、JSON 编解码、仿真或综合，不能外推到大型工程。

[8 个独立进程](measurements/stage-7a-peaks.csv)分别测量每项编辑的冷、热峰值 RSS。冷侧 2,180～2,184 KiB，热侧 2,180～2,228 KiB。每项仅取一次 Linux `VmHWM`，包含程序加载和源文件，热侧还包含初始基线构建，无法由此推算缓存的净占用。

### 单模块回归

CLI 统一使用工程入口。为核对单文件代价，同机交错运行 0.4.0 与 0.5.0 两份静态候选，沿用 [6c 的测量和检查](stage-6c.md#性能基线)，未与其他时段的绝对耗时相除。

- [Fifo2 短测](measurements/stage-7a-short.csv)每项 101 对。首次有效输出的解释器中位数从 1.680 ms 变为 1.718 ms，首错从 1.810 ms 变为 1.831 ms。完整 192 拍的 P95 从 5.601 ms 变为 6.609 ms。SV 加 Icarus 首次有效输出的 P95 从 11.393 ms 变为 13.177 ms。
- [三档长回归](measurements/stage-7a-long.csv)每项 7 对。最长档三电路、三引擎的端到端中位数变化均在 1% 以内，解释器峰值 RSS 中位数从 1,860 增至 2,116 KiB。短档 Fifo2 的 SV 加 Icarus 中位数增加 5.5%，[另测 21 轮](measurements/stage-7a-fifo-rtl.csv)的配对差中位数为 +0.213 ms，低于同轮两次基线之差的绝对值中位数 2.480 ms。
- [短测复查](measurements/stage-7a-fifo-short.csv)每轮运行两次旧版和一次新版，共 101 轮。完整 192 拍解释器 P95 为 8.376 → 8.054 ms，未复现初测的尾延迟增长。三拍填满两槽的解释器配对差中位数为 +0.072 ms，略高于重复基线波动 0.067 ms。
- [三拍专项](measurements/stage-7a-fifo-fill.csv)再做 101 轮，同时加入使用旧单文件 CLI 路径的 0.5.0 对照构建。正式版比 0.4.0 慢 32.3 µs，85 轮偏慢，重复基线波动 19.2 µs。只查版本时差 8.9 µs，完成编译和解释器初始化、遇到空激励即退出时差 32.2 µs。正式版与同版单文件入口的三拍差为 9.9 µs。主要差异在处理第一条激励之前就已出现，工程入口贡献了其中一部分。这些测量不能把差值直接归给逐拍求值。保留统一入口以维持[诊断一致性](../tests/project_cli.rs)，在 [7d](roadmap.md#7d-第一轮系统性性能优化)继续拆分进程启动和前端耗时。

### 复现命令

验收使用 Rust、Python 3.10+、Icarus 和 Yosys。项目计时示例只依赖 Rust，峰值采样需 Linux。选择本机允许使用的逻辑核。

```sh
cargo fmt --check
cargo test --locked --all-targets
cargo clippy --locked --all-targets -- -D warnings
cargo build --release --locked
RUSTFLAGS="-C target-feature=+crt-static" cargo build --locked --release \
    --target x86_64-unknown-linux-gnu --bin xumi --example measure_project
bin=target/x86_64-unknown-linux-gnu/release/xumi
m=target/x86_64-unknown-linux-gnu/release/examples/measure_project
out=target/stage7a
mkdir -p "$out"
python3 -m unittest discover -s experiments/stage7a -t .
python3 -m experiments.stage7a --compiler target/release/xumi --json "$out/release.json"
python3 -m experiments.stage7a --compiler "$bin" --json "$out/static.json"
taskset -c 13 "$m" > "$out/project.csv"
taskset -c 13 "$m" --peaks > "$out/peaks.csv"
```

额外的单模块对照沿用 [6c](stage-6c.md#复现测量)的静态版与[外置 ORC 环境](../experiments/orc/MEASURE.md)，需 GNU time 和 LLVM。以下在临时目录构建旧版和用于定位的单文件 CLI。单文件对照只替换入口文件，其 SHA-256 为 `f2e8b847997ea8e3bb45d5c381c853ac879b953bb7b3b3585d345597e46cad2e`。它仅用于测量，正式版保留统一的工程入口。

```sh
set -e
for rev in 6606dc4943c9 0c4bfb3cd174; do
    dir=$(mktemp -d)
    git archive "$rev" Cargo.toml Cargo.lock src | tar -x -C "$dir"
    if [ "$rev" = 0c4bfb3cd174 ]; then
        git show 9b5ead473762:src/main.rs > "$dir/src/main.rs"
    fi
    (cd "$dir" && RUSTFLAGS="-C target-feature=+crt-static" cargo build --locked --release --target x86_64-unknown-linux-gnu)
    cp "$dir/target/x86_64-unknown-linux-gnu/release/xdl" "$out/$rev"
done
taskset -c 13 python3 -m experiments.stage6c.compare --baseline "$out/6606dc4943c9" --compiler "$bin" --out "$out/pairs"
taskset -c 13 python3 -m experiments.stage7a.recheck --baseline "$out/6606dc4943c9" --compiler "$bin" --out "$out/pairs"
taskset -c 13 python3 -m experiments.stage7a.recheck --baseline "$out/6606dc4943c9" --compiler "$bin" --out "$out/pairs" --direct "$out/0c4bfb3cd174"
```
