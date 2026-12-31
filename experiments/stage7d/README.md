# 7d.1 基准合同

对照同一份两态激励、引脚和观察顺序。用 [6b 流式基准](../orc/MEASURE.md)的三组最长轨迹（含开头两条）、7a 的 Pair 基本配置重复 32 遍、7c 的 DIV=8 UART 连发 256 帧和五层 Rig 重复 8 遍。共六组。初次复位前未知，省略第一次沿前。后续复位仍检查沿前，队列使用本拍下游就绪。组合加法器只检查组合结果。独立模型产生[固定摘要](cases.py)，不读取候选硬件 IR 或输出。默认仍为 7d.1 的六组，含 Pipe 的新增四组按下方扩充集单独运行。

- Rust、Icarus 和 Verilator 各自输出完整轨迹。第一条不一致、未知位、缺行、多行、错误退出、超时均不能记为通过。故意翻转一位、打乱样本及删除尾部验证检查器。时间包围实际工作，预期的构造和工具安装排除。
- 短测截至独立核对开头两项。长测覆盖完整轨迹，区分只运行已建好的模型、冷构建到通过、预解码内核、输出传输与外部检查。内核捕获所有结果，在计时段外逐条校验。三种引擎均从相同初态开始。
- 完整构建不少于 7 轮，确定性轮换引擎顺序。短编辑做 101 对。每个负载单独保留轮次、输入摘要、工具版本、工作目录策略与进程峰值。以同一指标 P50 为基线，7 轮报范围，101 轮另报 P95。预先定义噪声带为中位绝对偏差的三倍除以中位数，保留极端样本。接近阈值时增加配对复测。
- 7d.2 对各负载先争取内核至少快 20%，且超过该项噪声带。Counter、Pair 重点看短测和状态开销，Adder65 检验超宽回退，Fifo2、UART、Rig 优先看长段端到端与分配量。短编辑与诊断 P95 不应超过原值加上较大者（5% 或相应噪声带）。不以测量波动或减少检查换取默认切换。

从仓库根执行 `python3 -m unittest experiments.stage7d.test_cases` 核对输入，依赖 Python 3.10+。每个阶段的结果只在实测机器和工作负载范围内解释。

## 重放方法

复核 7d.2–7d.4 的历史归档需要本地 Git 保留 [1.0.0 的示例快照](../legacy_release.py)。`summary_*` 和首错回放按当时的电路、驱动位置和实例名检查。单独采样与 `--summary` 仍读取当前工程；重做历史测量请在相应修订下运行。

在仓库根执行。需要 Rust、Python、Linux、GNU time、taskset、C/C++、Make、Icarus（含 VPI 头文件）与 Verilator（支持定时和 DPI-C）。CPU 编号按本机可用范围调整。另建一份插桩二进制，默认版测吞吐。请使用空输出目录。

```sh
set -e
triple=x86_64-unknown-linux-gnu
out=target/stage7d
mkdir -p "$out"
export RUSTFLAGS="-C target-feature=+crt-static"
cargo build --locked --release --target "$triple" --bin xumi --example profile_replay --example measure_uart
cargo build --locked --release --target "$triple" --features profile-replay --target-dir target/profiled --example profile_replay
dir=target/$triple/release
python3 -m unittest discover -s experiments/stage7d -t .
python3 -m experiments.stage7c --compiler "$dir/xumi" --json "$out/uart-check.json"
taskset -c 13 "$dir/examples/measure_uart" > "$out/uart-edits.csv"
taskset -c 13 python3 -m experiments.stage7c.measure --compiler "$dir/xumi" --csv "$out/uart-latency.csv"
taskset -c 13 python3 -m experiments.stage7d.measure --compiler "$dir/xumi" --build-cpus 10-13 --csv "$out/replay.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --compiler "$dir/xumi" --csv "$out/edits.csv"
taskset -c 13 python3 -m experiments.stage7d.profile --compiler "$dir/xumi" --ordinary "$dir/examples/profile_replay" --instrumented "target/profiled/$triple/release/examples/profile_replay" --csv "$out/profile.csv"
```

快速检查时，三条 `stage7d` 命令分别加 `--rounds 1`，`stage7c.measure` 加 `--rounds 1 --bursts 1`。结果仅作冒烟。

## 进入 7d.2 前的扩充集

每轮 18,824 个样本。只增加三引擎重放和 Rust 分段剖析，原六组编辑与 7c 同机复测沿用上方命令，单独存档。在同一编译器上保留两个目录，便于逐负载复测。短测仍只取前两项，握手、复位和结果延迟以完整重放为准。

| 负载 | 样本 | 观测 |
| --- | ---: | --- |
| [Pipe](../project_manifest/fixtures.py) | 6,464 | 两级队列 101 拍重放 64 遍，每段结束队列均已排空。检查后续复位沿前以及本拍下游就绪产生的反压 |
| [RoundRobinTx](../round_robin/oracle.py) | 4,104 | 两路输入、仲裁选择、有效载荷、下游就绪和 UART 串行线。DIV=3 |
| [Alu32](../rv32/parts/oracle.py) | 4,160 | 纯组合，覆盖 16 个操作码、边界和移位量。其余 R1 部件单独验收 |
| [Mac2](../mac/oracle.py) | 4,096 | 权重装载、相邻两级的激活值与部分和。单个乘法器的穷举另验 |

按上方命令重建静态编译器、普通与插桩版 `profile_replay`，沿用 `triple` 和 `dir`。用空目录保存正式七轮结果。汇总会拒绝混用两组报告、缺项或不完整轮次。

```sh
set -e
extra=target/stage7d-extended
mkdir -p "$extra"
taskset -c 13 python3 -m experiments.stage7d.measure --suite extended --compiler "$dir/xumi" --build-cpus 10-13 --csv "$extra/replay.csv"
taskset -c 13 python3 -m experiments.stage7d.profile --suite extended --compiler "$dir/xumi" --ordinary "$dir/examples/profile_replay" --instrumented "target/profiled/$triple/release/examples/profile_replay" --csv "$extra/profile.csv"
python3 -m experiments.stage7d.summary --suite extended "$extra"
```

## 7d.2a 交互与批量输出

本阶段仅比较 Xumi CLI。Linux 上需要 Rust、Python 3.10+、GNU time、Git、taskset。沿用静态构建。旧版 `104d9be11075`、共用缓冲试验版 `595407600887` 与最终分开路径版 `c60232d7d34d` 分别保留。用空目录运行。交互及传输以 `--rounds 1` 冒烟，配对编辑用 `--rounds 4`。正式汇总会拒绝缩减样本。构建只需每版各做一次。

```sh
set -e
out=$PWD/target/measure-7d2a
triple=x86_64-unknown-linux-gnu
export RUSTFLAGS="-C target-feature=+crt-static"
mkdir -p "$out/old"
git archive 104d9be11075 | tar -xC "$out/old"
(cd "$out/old" && cargo build --locked --release --target "$triple" --bin xumi)
cargo build --locked --release --target "$triple" --bin xumi
old="$out/old/target/$triple/release/xumi"
new="$PWD/target/$triple/release/xumi"
taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old" --candidate "$new" --csv "$out/interactive.csv"
taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old" --candidate "$new" --rounds 1010 --csv "$out/interactive-repeat.csv"
taskset -c 13 python3 -m experiments.stage7d.transport --baseline "$old" --candidate "$new" --batch-size 256 --csv "$out/transport.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --baseline "$old" --compiler "$new" --rounds 404 --csv "$out/edits-paired.csv"
python3 -m experiments.stage6b.check_extra --compiler "$new" --batch-size 7
```

- [交互](interactive.py)每例每版各启动成功和故障两个进程，输入一行，读到正确的整行才继续。时限 5 秒。首响应和首错分别含各自进程启动至核对通过的时间。第二条和故障行的延迟从发送对应请求算起。首次 101 对，超限再测 1,010 对，两份都保留。每轮交换版本顺序。P95 取升序第 `ceil(0.95 × n)` 项，允许增幅取 5% 与基线 `3 × MAD / P50` 的较大者。
- [传输](transport.py)同一输入文件分别跑旧版默认、新版默认和新版显式批量。每轮轮换三种模式、交换管道与文件顺序。每次均新建进程，计启动至完整输出与退出，复用 `profile.transfer`。管道收取在计时内，文件回读和两侧字节核对在计时外。没有 `fsync`。每组另用 GNU time 各测一次峰值。命令可加 `--cases pipe mac2` 做局部检查。仅完整十组至少七轮可汇总。
- [构建会话](edits.py)用两个临时目录和两个常驻进程逐步交错。每版仍对照新进程。保留 `cold_ns`、`warm_ns` 为候选，另记 `baseline_cold_ns`、`baseline_warm_ns`。两种版本先后顺序与冷热先后顺序交叉，每四轮各组合出现一次。`--session` 未启用仿真批处理。
- `interactive` 和 `transport` 的 `--summary` 输入为 CSV 文件，需要同名的 JSON。核对[验收记录](../../docs/stage-7d2a.md)时从仓库根执行以下命令。

```sh
saved=docs/measurements/stage-7d2a
python3 -m experiments.stage7d.summary_2a "$saved"
```

## 7d.2b 采样与分配

在仓库根用当前脚本比较 `4d3ffbca1f70` 和 `67b68440eb1e`。依赖和绑核方法同 [7d.2a](#7d2a-交互与批量输出)。使用空目录分别构建普通和插桩版，快照中只需 Rust 源码与构建依赖。路径、编译器和链接环境可能影响二进制摘要。首次运行可用 `--rounds 1` 冒烟，配对编辑至少 4 轮，正式汇总按下列轮次运行。

```sh
set -e
out=$PWD/target/measure-7d2b
triple=x86_64-unknown-linux-gnu
export RUSTFLAGS="-C target-feature=+crt-static"
for side in old new; do
    rev=4d3ffbca1f70
    if [ "$side" = new ]; then rev=67b68440eb1e; fi
    mkdir -p "$out/$side"
    git archive "$rev" | tar -xC "$out/$side"
    (
        cd "$out/$side"
        cargo build --release --locked --target "$triple" --bin xumi --example profile_replay
        cargo build --release --locked --target "$triple" --target-dir target/profiled \
            --features profile-replay --example profile_replay
        cp "target/$triple/release/xumi" .
        cp "target/$triple/release/examples/profile_replay" .
        cp "target/profiled/$triple/release/examples/profile_replay" profile_instrumented
    )
done
old=$out/old
new=$out/new
taskset -c 13 python3 -m experiments.stage7d.sampling \
    --baseline "$old/profile_replay" --candidate "$new/profile_replay" \
    --baseline-profile "$old/profile_instrumented" --candidate-profile "$new/profile_instrumented" \
    --rounds 10 --csv "$out/sampling.csv"
for rounds in 101 1010; do
    name=interactive
    if [ "$rounds" = 1010 ]; then name=interactive-repeat; fi
    taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old/xumi" \
        --candidate "$new/xumi" --rounds "$rounds" --csv "$out/$name.csv"
done
taskset -c 13 python3 -m experiments.stage7d.transport --baseline "$old/xumi" \
    --candidate "$new/xumi" --batch-size 256 --rounds 7 --csv "$out/transport.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --baseline "$old/xumi" \
    --compiler "$new/xumi" --rounds 404 --csv "$out/edits-paired.csv"
python3 -m experiments.stage7d.sampling --summary "$out/sampling.csv"
python3 -m experiments.stage7d.summary_2a "$out"
```

[采样脚本](sampling.py)固定十组完整激励。每轮先连续测两版普通程序，再反序运行两版插桩程序。各组轮换哪一版先跑。无插桩程序计内核时间，GNU time 记录进程峰值。插桩版分解时间，再从复位重放统计分配。探针必须写出与观察数对应的编码长度，全部输出逐端口核对独立预期。CLI 另按字节核对。`sampling` 默认限定从映射到槽位的对照。普通 `profile` 会把 `capture` 记录在同名 JSON，并拒绝普通版和插桩版的采样方式不一致。

复核[已归档结果](../../docs/stage-7d2b.md)无需重新计时。

```sh
saved=docs/measurements/stage-7d2b
python3 -m experiments.stage7d.sampling --archived-summary "$saved/sampling.csv"
python3 -m experiments.stage7d.summary_2a "$saved"
```

## 7d.2c 定宽运算

先运行 `cargo test --locked --test fixed_width`，再运行 `python3 -m experiments.stage7d.widths --compiler target/release/xumi`。后者需要 Python 3.10+、Icarus 与已构建的 Rust release，使用独立整数预期核对隐式单步、显式事件及两种 RTL，并注入丢进位错误。

[采样脚本](sampling.py)的 `--arithmetic` 要求两版都保留完整的槽位轨迹，另记录 `arithmetic` 并报告求值耗时。7d.2b 没有此字段，按其实现记作 `biguint`。普通版和插桩版的标记必须一致。十组固定电路里，Adder65 应走 `u128`，其余九组走 `u64`。复核[验收报告](../../docs/stage-7d2c.md)中的原始数据可用以下命令。

```sh
saved=docs/measurements/stage-7d2c
python3 -m experiments.stage7d.summary_2c "$saved"
python3 -m experiments.stage7d.summary_2a "$saved"
```

以下为完整复测，沿用 [7d.2b](#7d2b-采样与分配) 依赖、绑核和计时边界。首次十组对照、原六组复测和两轮编辑分别保留，使用不同目录避免覆盖。重新构建前选用空输出目录。

```sh
set -e
out=$PWD/target/measure-7d2c
triple=x86_64-unknown-linux-gnu
export RUSTFLAGS="-C target-feature=+crt-static"
for side in old new; do
    rev=5d66f94ccc23
    if [ "$side" = new ]; then rev=9c6b3179cfe0; fi
    mkdir -p "$out/$side"
    git archive "$rev" | tar -xC "$out/$side"
    (
        cd "$out/$side"
        cargo build --release --locked --target "$triple" --bin xumi --example profile_replay
        cargo build --release --locked --target "$triple" --target-dir target/profiled \
            --features profile-replay --example profile_replay
        cp "target/$triple/release/xumi" .
        cp "target/$triple/release/examples/profile_replay" .
        cp "target/profiled/$triple/release/examples/profile_replay" profile_instrumented
    )
done
old=$out/old
new=$out/new
python3 -m experiments.stage7d.widths --compiler "$old/xumi"
python3 -m experiments.stage7d.widths --compiler "$new/xumi"
for rounds in 101 1010; do
    name=interactive
    if [ "$rounds" = 1010 ]; then name=interactive-repeat; fi
    taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old/xumi" \
        --candidate "$new/xumi" --rounds "$rounds" --csv "$out/$name.csv"
done
taskset -c 13 python3 -m experiments.stage7d.sampling --arithmetic \
    --baseline "$old/profile_replay" --candidate "$new/profile_replay" \
    --baseline-profile "$old/profile_instrumented" --candidate-profile "$new/profile_instrumented" \
    --rounds 10 --csv "$out/sampling.csv"
taskset -c 13 python3 -m experiments.stage7d.transport --baseline "$old/xumi" \
    --candidate "$new/xumi" --batch-size 256 --rounds 7 --csv "$out/transport.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --baseline "$old/xumi" \
    --compiler "$new/xumi" --rounds 404 --csv "$out/edits-paired.csv"
mkdir -p "$out/recheck"
taskset -c 13 python3 -m experiments.stage7d.profile --compiler "$new/xumi" \
    --ordinary "$new/profile_replay" --instrumented "$new/profile_instrumented" \
    --rounds 7 --csv "$out/recheck/profile.csv"
taskset -c 13 python3 -m experiments.stage7d.paired --baseline "$old/profile_replay" \
    --candidate "$new/profile_replay" --csv "$out/recheck/paired.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --baseline "$old/xumi" \
    --compiler "$new/xumi" --rounds 404 --csv "$out/recheck/edits-paired.csv"
python3 -m experiments.stage7d.summary_2c "$out"
python3 -m experiments.stage7d.summary_2a "$out"
```

## 7d.2d 执行计划

用下列命令复查[取舍与数据](../../docs/stage-7d2d.md)。第一份汇总检查相邻实验的二进制摘要、槽位及指令数、轨迹、计时分项和复测。第二份检查逐条启动、完整传输与增量编辑。

```sh
saved=docs/measurements/stage-7d2d
python3 -m experiments.stage7d.summary_2d "$saved"
python3 -m experiments.stage7d.summary_2a "$saved"
cargo test --locked --test plan_semantics --test shared_plan --test plan_workloads
```

[plans](plans.py) 在普通进程中先构建工程，再计 `model_ns`，含层次展开、编译指令、状态初始化和列出观察端口。输入与预期解码、预解码重放、独立核对和编码分开计。7d.2c 探针缺少槽位、指令两列，旧值留空。[reuse](reuse.py) 每对只构建一次工程，`--repeat` 先连续重建两次，再从同一个 `Build` 连续请求计划两次，`--repeat-reverse` 交换两种模式的次序。每次重新解码、从复位重放、核对全部观察点并编码。第二次建模包含重新分配状态。末列先按轮相加第二次建模和内核，再计算配对变化。两种模式都不带插桩。

用空目录重新采集时从仓库根运行，沿用 [7d.2c](#7d2c-定宽运算) 的环境和 CPU 绑定。`compact`、`compiled`、`cache` 和 `dispatch` 分别比较相邻的实现，`retained` 核查单次运行相对只加预编译的变化，`overall` 直接比较 7d.2c 与最终候选。附加的 `layout-*` 实验固定在逻辑 CPU 11，使用 GNU ld 2.46 按名称排列节，核对布局敏感性。其余配对在逻辑 CPU 13。`profile-replay` 构建只测分项和分配。它的 `validate_ns`、`drive_ns` 已经包含在 `dispatch_ns` 内。

```sh
set -e
out=$PWD/target/measure-7d2d
triple=x86_64-unknown-linux-gnu
export RUSTFLAGS="-C target-feature=+crt-static"
for side in old compact compiled nested new; do
    case "$side" in
        old) rev=440320a3df66 ;;
        compact) rev=cbf88b2fc678 ;;
        compiled) rev=767eb7f3ad8a ;;
        nested) rev=f0ee8a42bd66 ;;
        new) rev=15260d661d01 ;;
    esac
    mkdir -p "$out/$side"
    git archive "$rev" | tar -xC "$out/$side"
    (
        cd "$out/$side"
        set -- --example profile_replay
        if [ "$side" = old ] || [ "$side" = new ]; then set -- "$@" --bin xumi; fi
        cargo build --release --locked --target "$triple" "$@"
        cp "target/$triple/release/examples/profile_replay" .
        if [ "$side" = compiled ] || [ "$side" = new ]; then
            cargo rustc --locked --release --target "$triple" --example profile_replay -- \
                -C link-arg=-Wl,--sort-section=name
            cp "target/$triple/release/examples/profile_replay" "$out/sorted-$side"
        fi
        if [ "$side" = old ] || [ "$side" = new ]; then cp "target/$triple/release/xumi" .; fi
        if [ "$side" = new ]; then
            cargo build --release --locked --target "$triple" --target-dir target/profiled \
                --features profile-replay --example profile_replay
            cp "target/profiled/$triple/release/examples/profile_replay" profile_instrumented
        fi
    )
done
unset RUSTFLAGS
old=$out/old
new=$out/new
for compiler in "$old/xumi" "$new/xumi"; do
    python3 -m experiments.stage7d.widths --compiler "$compiler"
done
for rounds in 101 1010; do
    name=interactive
    if [ "$rounds" = 1010 ]; then name=interactive-repeat; fi
    taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old/xumi" \
        --candidate "$new/xumi" --rounds "$rounds" --csv "$out/$name.csv"
done
for name in layout-default layout-compiled layout-new layout-paired; do
    case "$name" in
        layout-default) a=compiled/profile_replay; b=new/profile_replay ;;
        layout-compiled) a=compiled/profile_replay; b=sorted-compiled ;;
        layout-new) a=new/profile_replay; b=sorted-new ;;
        layout-paired) a=sorted-compiled; b=sorted-new ;;
    esac
    taskset -c 11 python3 -m experiments.stage7d.plans --baseline "$out/$a" \
        --candidate "$out/$b" --rounds 10 --csv "$out/$name.csv"
done
for name in compact compiled cache dispatch retained overall; do
    case "$name" in
        cache) a=compiled; b=nested ;;
        dispatch) a=nested; b=new ;;
        retained) a=compiled; b=new ;;
        compact) a=old; b=compact ;;
        compiled) a=compact; b=compiled ;;
        overall) a=old; b=new ;;
    esac
    taskset -c 13 python3 -m experiments.stage7d.plans --baseline "$out/$a/profile_replay" \
        --candidate "$out/$b/profile_replay" --rounds 10 --csv "$out/$name.csv"
done
taskset -c 13 python3 -m experiments.stage7d.reuse --probe "$new/profile_replay" \
    --rounds 10 --csv "$out/reuse.csv"
taskset -c 13 python3 -m experiments.stage7d.transport --baseline "$old/xumi" \
    --candidate "$new/xumi" --rounds 7 --batch-size 256 --csv "$out/transport.csv"
taskset -c 13 python3 -m experiments.stage7d.edits --baseline "$old/xumi" \
    --compiler "$new/xumi" --rounds 404 --csv "$out/edits-paired.csv"
mkdir -p "$out/profile"
for suite in base extended; do
    taskset -c 13 python3 -m experiments.stage7d.profile --compiler "$new/xumi" \
        --ordinary "$new/profile_replay" --instrumented "$new/profile_instrumented" \
        --suite "$suite" --rounds 7 --csv "$out/profile/$suite.csv"
done
taskset -c 13 python3 -m experiments.stage7d.paired --baseline "$old/profile_replay" \
    --candidate "$new/profile_replay" --csv "$out/profile/paired.csv"
python3 -m experiments.stage7d.summary_2d "$out"
python3 -m experiments.stage7d.summary_2a "$out"
```

## 7d.2e 常驻编辑与重放

先核对[协议、结果和边界](../../docs/stage-7d2e.md)。从仓库根运行。第一份汇总复核两次长会话的输入、逐步失效、响应摘要、内存和修复前后的流式首错。第二份复核十组传输、旧编译会话和全部交互指标。采集长会话需要 Linux 的 `/proc`，示例以 Python 3.14.4、Rust 1.93.1 运行。

```sh
saved=docs/measurements/stage-7d2e
python3 -m experiments.stage7d.summary_2e "$saved"
python3 -m experiments.stage7d.summary_2a "$saved"
python3 -m unittest experiments.stage7d.test_long_session
cargo test --locked --test session_v1 --test replay_bundle --test error_context
cargo build --locked --release --bin xumi
python3 -m experiments.stage7d.check_bundles --compiler target/release/xumi
```

[错误包回归](check_bundles.py)独立于计时。在同一进程内编辑 150 次，保存实际失败输入，轮流改动一个源文件、约束或激励，核对 `E_STALE`，并换到空目录独立重放。[长会话](long_session.py)分别在两份独立目录执行同等写入和请求，每轮 25 次，初次构建单列。`--rounds` 取不小于 4 的偶数，保证同类编辑冷热在先次数相同。`--summary` 可单独检查任一长会话 CSV 和同名 JSON。

重新测量使用空输出目录。构建三个版本时关闭插桩，所有测量均在同一个逻辑 CPU 串行运行。按本机可用核调整 `cpu`。

```sh
set -e
out=$PWD/target/measure-7d2e
cpu=13
triple=x86_64-unknown-linux-gnu
for rev in b5d739f36023 e91e22d59eba cbf390b34b09; do
    mkdir -p "$out/$rev"
    git archive "$rev" | tar -xC "$out/$rev"
    (
        cd "$out/$rev"
        RUSTFLAGS="-C target-feature=+crt-static" cargo build --release --locked --target "$triple" --bin xumi
        cp "target/$triple/release/xumi" .
    )
done
old=$out/b5d739f36023/xumi
new=$out/cbf390b34b09/xumi
python3 -m experiments.stage7d.check_bundles --compiler "$new"
taskset -c "$cpu" python3 -m experiments.stage7d.interactive --baseline "$old" --candidate "$out/e91e22d59eba/xumi" --rounds 1010 --csv "$out/before.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.long_session --compiler "$new" --rounds 6 --csv "$out/long-session.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.long_session --compiler "$new" --rounds 40 --csv "$out/long-repeat.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.interactive --baseline "$old" --candidate "$new" --rounds 101 --csv "$out/interactive.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.interactive --baseline "$old" --candidate "$new" --rounds 1010 --csv "$out/interactive-repeat.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.transport --baseline "$old" --candidate "$new" --csv "$out/transport.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.edits --baseline "$old" --compiler "$new" --rounds 404 --csv "$out/edits-paired.csv"
python3 -m experiments.stage7d.summary_2e "$out"
python3 -m experiments.stage7d.summary_2a "$out"
```

### 8b.2 增补的镜像输入与离线重放

本节用当前仓库的编译器。上面的 7d 历史版本和测量数据均不含镜像。运行 `cargo test --locked --test storage_session` 可复核[两种会话、镜像替换及错误包](../../tests/storage_session.rs)。

- Xumi 用 `init CODE` 引用逻辑名。命令行可重复指定 `--image CODE=code.hex`。固定文件会话 `--session` 在启动时绑定路径，每次构建重读文件。V1 每行给出完整的 `"images":{"CODE":"code.hex"}`，省略等于空对象。相对路径按进程工作目录解析。名称按 ASCII 标识符检查，镜像不能与其他输入指向同一文件。
- ROM 必须初始化，RAM 可省略初值。镜像从地址 0 起，每行一个无 `0x` 前缀的十六进制字，允许空行与 `//` 注释，字数等于深度。缺少绑定、字数不符或超宽报 `E_IMAGE`。镜像内容出错时 V1 的 `primary` 指向镜像，`secondary` 指向引用处。读取失败报 `E_IO`，快照不完整时不会生成错误包。
- 改动镜像文本会使使用它的特化和调用者失效。失败的构建保留上次成功快照。请求之间不延续仿真状态。解释器可用 `--events FILE --known-bits` 逐位查看 `value` 和 `known`。V1 保留整数或 `null` 的事件结果。ORC 暂不支持存储端口与显式事件。

下面给[五字 RAM](../../examples/storage/ram.xum) 加入镜像，将第二个字改成超出 8 位的 `100`，捕获首错后修复输入。用 Bash 在仓库根运行。

```sh
cargo build --locked --bin xumi
(
    set -eu
    xumi=$PWD/target/debug/xumi
    tmp=$(mktemp -d "$PWD/target/images.XXXXXXXX")
    trap 'rm -r "$tmp"' EXIT
    sed 's/depth D$/depth D init CODE/' examples/storage/ram.xum > "$tmp/Ram.xum"
    cd "$tmp"
    printf '12\n34\n56\n78\n9a\n' > code.hex
    echo '{}' | "$xumi" Ram.xum --image CODE=code.hex --session

    printf '12\n100\n56\n78\n9a\n' > code.hex
    req='{"version":1,"top":"Ram.xum","images":{"CODE":"code.hex"},"capture":true}'
    if echo "$req" | "$xumi" --session-v1 > reply.json; then exit 1; fi
    python3 -c 'import json,sys; print(json.dumps(json.load(sys.stdin)["bundle"]))' < reply.json > failure.json
    "$xumi" --replay-bundle failure.json --verify-files
    printf '12\n34\n56\n78\n9a\n' > code.hex
    "$xumi" --replay-bundle failure.json
    if "$xumi" --replay-bundle failure.json --verify-files; then exit 1; fi
)
```

首次带 `--verify-files` 重放应复现 `code.hex` 第 2 行的 `E_IMAGE` 并退出 0。修复后离线重放仍可复现，加上 `--verify-files` 则报 `E_STALE`。保存响应中的 `bundle` 对象即可。它包含当时的请求、镜像原文和其他依赖，文件摘要覆盖原始 UTF-8 字节，清单摘要绑定逻辑名、路径和文件摘要。提交或转发错误包前应检查其中的源码、固件和激励。

## 7d.2f 综合取舍

[阶段结果](../../docs/stage-7d2f.md)保留 7d.2 开始前的十组输入。核对归档只需 Python 标准库和仓库中的源例。汇总按原始值比较两轮配对内核与旧版波动带，并对照优化前的七轮中位数。完整反馈、短测、峰值和链接布局分开列出。

```sh
python3 -m experiments.stage7d.summary_2f docs/measurements/stage-7d2f
python3 -m unittest discover -s experiments/stage7d -t .
```

从仓库根重新采集。依赖沿用[重放方法](#重放方法)，还需 Git、GNU ld、Yosys 和 Linux `/proc`。旧版为 `104d9be11075`，预编译对照为 `767eb7f3ad8a`，候选为 `b8b6317f251f`。使用空目录并按机器调整核号。三引擎和分段测量用 CPU 9，只有 Verilator 的 C++ 编译可用 8～11。链接对照用 12，其他配对用 13。每组只用一份普通探针计内核，插桩二进制仅记录分段与分配。

```sh
set -e
out=$PWD/target/measure-7d2f
triple=x86_64-unknown-linux-gnu
old=$out/old
new=$out/new
mkdir -p "$out"/{base,extended,layout}
for side in old new compiled; do
    case "$side" in
        old) rev=104d9be11075 ;;
        new) rev=b8b6317f251f ;;
        compiled) rev=767eb7f3ad8a ;;
    esac
    mkdir "$out/$side"
    git archive "$rev" | tar -xC "$out/$side"
    (
        cd "$out/$side"
        export RUSTFLAGS="-C target-feature=+crt-static"
        dir=target/$triple/release
        set -- --example profile_replay
        if [ "$side" != compiled ]; then set -- "$@" --bin xumi; fi
        cargo build --release --locked --target "$triple" "$@"
        cp "$dir/examples/profile_replay" .
        cargo rustc --release --locked --target "$triple" --example profile_replay -- -C link-arg=-Wl,--sort-section=name
        cp "$dir/examples/profile_replay" sorted
        if [ "$side" != compiled ]; then
            cp "$dir/xumi" .
            cargo build --release --locked --target "$triple" --features profile-replay --example profile_replay
            cp "$dir/examples/profile_replay" instrumented
        fi
    )
done
```

先核对单文件、双格式和诊断。`check_formats` 用空环境启动两版编译器，单独解析每种 RTL 后才加载测试台。`check_session` 在同一进程切换十个工程，逐个注入末行失配，核对离线重放和修复。`check_bundles` 覆盖变更中的多文件工程和过期依赖。

```sh
python3 -m experiments.stage7d.check_formats --baseline "$old/xumi" --compiler "$new/xumi"
python3 -m experiments.stage7d.check_session --compiler "$new/xumi"
for s in stage5 stage5.check_extra stage6a stage6b stage6b.check_extra stage6c stage7a stage7b stage7c \
         hierarchy_probe.rig hierarchy_probe.pipe round_robin local_bus rv32.parts mac stage7d.widths stage7d.check_bundles; do
    python3 -m "experiments.$s" --compiler "$new/xumi"
done
for batch in 7 256; do
    python3 -m experiments.stage6b.check_extra --compiler "$new/xumi" --batch-size "$batch"
done
```

[短测](short.py)从新进程启动直到核对两条和完成行。[完整反馈](feedback.py)计入 GNU time、工具启动与独立核对，四种模式按平衡顺序交换位置和相邻项。批量只用于完整轨迹，短测和构建部分沿用原命令。短进程的时间不重复加到完整耗时。下面按顺序运行以免同核争用，原采集在不同核上也有并行任务。

```sh
for suite in base extended; do
    taskset -c 9 python3 -m experiments.stage7d.measure --suite "$suite" --compiler "$new/xumi" --build-cpus 8-11 --rounds 7 --csv "$out/$suite/replay.csv"
    taskset -c 9 python3 -m experiments.stage7d.profile --suite "$suite" --compiler "$new/xumi" --ordinary "$new/profile_replay" --instrumented "$new/instrumented" --rounds 7 --csv "$out/$suite/profile.csv"
    dest=$out
    if [ "$suite" = extended ]; then dest=$out/extended; fi
    taskset -c 13 python3 -m experiments.stage7d.edits --suite "$suite" --baseline "$old/xumi" --compiler "$new/xumi" --rounds 404 --csv "$dest/edits-paired.csv"
done
taskset -c 13 python3 -m experiments.stage7d.transport --baseline "$old/xumi" --candidate "$new/xumi" --batch-size 256 --rounds 7 --csv "$out/transport.csv"
for suffix in '' -repeat; do
    if [ -z "$suffix" ]; then
        stream=101 short=404 edits=6 feedback=12 kernels=20 long=long-session
    else
        stream=1010 short=1010 edits=40 feedback=16 kernels=10 long=long-repeat
    fi
    taskset -c 13 python3 -m experiments.stage7d.interactive --baseline "$old/xumi" --candidate "$new/xumi" --rounds "$stream" --csv "$out/interactive$suffix.csv"
    taskset -c 13 python3 -m experiments.stage7d.short --baseline "$old/xumi" --candidate "$new/xumi" --rounds "$short" --csv "$out/short$suffix.csv"
    taskset -c 13 python3 -m experiments.stage7d.long_session --compiler "$new/xumi" --rounds "$edits" --csv "$out/$long.csv"
    taskset -c 9 python3 -m experiments.stage7d.feedback --baseline "$old/xumi" --candidate "$new/xumi" --rounds "$feedback" --csv "$out/feedback$suffix.csv"
    taskset -c 13 python3 -m experiments.stage7d.sampling --overall --rounds "$kernels" --baseline "$old/profile_replay" --baseline-profile "$old/instrumented" --candidate "$new/profile_replay" --candidate-profile "$new/instrumented" --csv "$out/overall$suffix.csv"
done
for name in default old new sorted recheck compiled-profile_replay compiled-sorted; do
    rounds=10
    case "$name" in
        default) a=old/profile_replay; b=new/profile_replay ;;
        old) a=old/profile_replay; b=old/sorted ;;
        new) a=new/profile_replay; b=new/sorted ;;
        sorted) a=old/sorted; b=new/sorted ;;
        recheck) a=new/profile_replay; b=new/sorted; rounds=20 ;;
        compiled-*) probe=${name#compiled-}; a=compiled/$probe; b=new/$probe ;;
    esac
    for suite in base extended; do
        taskset -c 12 python3 -m experiments.stage7d.paired --baseline "$out/$a" --candidate "$out/$b" --suite "$suite" --rounds "$rounds" --csv "$out/layout/$name-$suite.csv"
    done
done
python3 -m experiments.stage7d.summary_2f "$out" --archive "$out/results" --layout-cpu 12
python3 -m experiments.stage7d.summary_2f "$out/results"
```

`--archive` 只写入新目录，收集正式样本、工具版本和二进制摘要。汇总重新检查完整轮次、输入和产物长度、编译器身份、计时组成、诊断和复测顺序。带宽、端到端与内核各自计算。保留每次测量的极端值。

## 7d.3 进程内 ORC

[阶段结果](../../docs/stage-7d3.md)区分进程内探针、真实 CLI、常驻命中与连续编辑。离线复核六份正式记录只需 Python 标准库和仓库中的用例，逐项检查工具身份、原始数据摘要、独立激励、顺序、计划命中与计时分项。附带的 `bridge.csv` 是两种已撤回试改的探索数据，单独保留。

```sh
python3 -m experiments.stage7d.summary_3 docs/measurements/stage-7d3
python3 -m unittest discover -s experiments/stage7d -t .
```

以下在 Linux x86-64 用 Bash 从仓库根执行。需要 Rust、Python 3.10+、GNU time、Git、taskset、readelf 和共享版 LLVM 21。若工具名带版本，先设 `export LLVM_CONFIG=llvm-config-21`。动态加载器需要能找到 libLLVM。默认版和静态版无需安装 LLVM。静态基线沿用 7d.2f 的 `b8b6317f251f`，本阶段编译器及探针可从 `22a37fc1cc84` 取回。用新的输出目录，核号按本机调整。双 RTL 对照还需 Icarus。

```sh
set -e
out="$PWD/target/stage7d3"
cpu=13
triple=x86_64-unknown-linux-gnu
mkdir -p "$out"/{jit,static,results,old}
jit="$out/jit"
plain="$out/static"
data="$out/results"
cargo test --locked --all-targets
cargo test --locked --all-targets --features llvm-orc
cargo build --locked --release --features llvm-orc --bin xumi --example orc_replay --example orc_edits
cp target/release/{xumi,examples/orc_replay,examples/orc_edits} "$jit/"
LLVM_CONFIG=/does/not/exist RUSTFLAGS='-C target-feature=+crt-static' cargo build --locked --release --target "$triple" --bin xumi
cp "target/$triple/release/xumi" "$plain/"
git archive b8b6317f251f | tar -xC "$out/old"
(
    cd "$out/old"
    RUSTFLAGS='-C target-feature=+crt-static' cargo build --locked --release --target "$triple" --bin xumi
    cp "target/$triple/release/xumi" .
)
if readelf -lW "$plain/xumi" | grep INTERP || readelf -dW "$plain/xumi" | grep NEEDED; then exit 1; fi
readelf -dW "$jit/xumi" | grep LLVM
(
    empty=$(mktemp -d)
    cp "$plain/xumi" examples/blink/{next.xum,short.jsonl} "$empty/"
    cd "$empty"
    env -i ./xumi next.xum -P CLK_HZ=18 -P BLINK_HZ=3 --sim short.jsonl
)
python3 -m experiments.stage7d.check_orc --compiler "$jit/xumi" --standalone "$plain/xumi"
python3 -m experiments.stage7d.check_formats --baseline "$out/old/xumi" --compiler "$plain/xumi"
for test in check_session check_bundles widths; do
    python3 -m "experiments.stage7d.$test" --compiler "$plain/xumi"
done
```

同一 CPU 上顺序采集。`replay` 的首次及复用均执行整个批次，`feedback` 比较有预期的文件重放和真实 V1，`edits` 单独核对编辑后重建范围。`session6` 和 `session40` 每轮各 25 次变更，分别运行 6 和 40 轮。`short` 保留静态版原有的前两条结果口径。

```sh
taskset -c "$cpu" python3 -m experiments.stage7d.orc_measure --compiler "$jit/xumi" --probe "$jit/orc_replay" --rounds 10 --csv "$data/replay.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.orc_feedback --compiler "$jit/xumi" --standalone "$plain/xumi" --rounds 12 --csv "$data/feedback.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.orc_edits --probe "$jit/orc_edits" --rounds 10 --csv "$data/edits.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.short --baseline "$out/old/xumi" --candidate "$plain/xumi" --rounds 404 --csv "$data/short.csv"
for rounds in 6 40; do
    taskset -c "$cpu" python3 -m experiments.stage7d.long_session --compiler "$jit/xumi" --engine orc --rounds "$rounds" --csv "$data/session$rounds.csv"
done
python3 -m experiments.stage7d.summary_3 "$data"
```

## 7d.4 引擎选择与回归

[测量合同和复现](ENGINE.md)固定六档输入、首错、统计与四项独立加测。[结论](../../docs/stage-7d4.md)按新进程、常驻换输入和四次复用分别判断。执行 `python3 -m experiments.stage7d.summary_4 docs/measurements/stage-7d4 --full` 可从原始记录重新计算各组耗时、收益和波动带。

## 配对复测

若原六组中出现大幅波动，保留原始数据，另跑一次完整 `profile`，再用两个版本的无插桩 `profile_replay` 交错复测。每组十对，各有五次旧版先跑和五次新版先跑。用相同预解码输入，检查全部样本。`paired.csv` 保留两边的二进制与激励摘要，报告每对内核耗时之比的中位数减一。

```sh
set -e
old=target/stage7d-old
mkdir -p "$old"
git archive f1590b822245 | tar -xC "$old"
triple=x86_64-unknown-linux-gnu
export RUSTFLAGS="-C target-feature=+crt-static"
(cd "$old" && cargo build --locked --release --target "$triple" --example profile_replay)
cargo build --locked --release --target "$triple" --example profile_replay
probe=target/$triple/release/examples/profile_replay
taskset -c 13 python3 -m experiments.stage7d.paired --baseline "$old/$probe" --candidate "$probe" --csv target/paired.csv
```

## 原始列与可比范围

- `replay.csv` 每轮轮换三条路径。RTL 路径每轮从空目录生成相同 SV，分别记录导出、单独解析、含测试台构建。仅 Verilator 的编译可用四核，单线程仿真。GNU time 包装和进程启退在计时内。`peak_kib` 取各命令报告的最大单进程 RSS，含编译。`run_kib` 单列完整轨迹运行峰值。没有相加并发子进程的内存。
- `first_two_ns` 含构建及独立短进程到前两条核对完成的时间。`total_ns` 含同一次构建、完整重放进程 `run_ns` 和外部字节校验 `verify_ns`，不加短进程。Rust 两次都从源码建模，编译在运行时间内。RTL 复用已编译的可执行文件。每个进程重新加载和复位，不清操作系统页缓存。
- 共用的 SV 测试台用 `$readmemb` 预载输入，沿前和沿后分别等待稳定，所有结果先留在内存。Icarus 的 VPI 与 Verilator 的 DPI-C 各调用四次同一单调时钟，分别计加载、内核与打印刷新。VPI 计时库在各轮前只编译一次。`kernel_ns` 包括激励赋值、延迟调度、求值和结果捕获。二者导出相同定宽二进制文本，无旧值的观察点填零。比较器核对每位和唯一完成行，工具结尾消息单独识别。
- `profile.csv` 使用同一刺激。Rust 的 `kernel_ns` 来自无插桩库，预解码后保留所有观察值。7d.1 至 7d.2a 调用 `Interpreter::step` 保留映射。7d.2b 起调用 `Interpreter::step_into`，连续存储输出，轨迹分配计入内核。另列内存中工程构建、层次展平与初始化、解码、核对和编码。解码额外含独立预期，编码含完成行。CLI 的 `--sim` 只接收输入，外部核对 JSONL。内存分段不能直接相加预测 CLI 耗时。`pipe_ns` 与 `file_ns` 交错记录相同 CLI 输出到管道或文件，计至进程退出，文件回读和结果比较在计时外，未调用 `fsync`。
- `instrumented_ns` 在另一份二进制上分解为求值、采样、状态提交与余项 `dispatch_ns`。余项含输入校验、驱动、循环与计时成本。再从复位单独重放，统计分配和重分配请求及新大小总和。该统计不代表存活字节或分配耗时。
- `edits.csv` 每个负载每轮先恢复初始工程，再依次原样、移动注释、变更逻辑、写错名称、修复。冷热交错，从写入到完整回复解析，冷含进程启动，热复用会话。每轮核对 SV 或首条诊断、重建范围。首轮另查 Verilog-2001 与 IR，计时外执行。热会话只做构建，仿真仍从复位开始。

正式轮次用 `python3 -m experiments.stage7d.summary target/stage7d` 核对候选身份、六组输入摘要、轮次数、求值次数和测量列，输出基准表。它不接受缩减轮数的报告。另按 7c 原命令保留 UART 的逐轮原始数据。
