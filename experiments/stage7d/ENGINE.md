# 7d.4 引擎比较合同

以 [7d.3](../../docs/stage-7d3.md) 的十组冻结输入为基准。`python3 -m unittest experiments.stage7d.test_engine_cases` 检查独立预期和拼接边界。每组长度依次取 2、64、1,024、原长一半、原长 N 和两倍原长。重放从初态开始。跨过 N 时计数连续，时序设计在第 N+1 拍再次复位并检查旧值。Fifo2 在第 49,155 拍输入反压，旧队列已满，`before.ready_in` 从上拍观察到的 1 变为 0。

## 采集前固定判据

- 各引擎独立核对带预期的完整 JSONL、所有观察点、首错、输出字节与实际引擎。错误请求记录原因，显式选择不支持的引擎不得暗中回退。保留离线可核验的每轮数据。
- 新进程比较默认静态解释器、带 LLVM 的解释器和 ORC。常驻 V1 各用独立进程，先预热，再逐轮变更输入长度并验证计划命中。六种顺序平衡交错，各 12 轮，最短档额外测到至少 101 对。记录从发起到完整接收结果的耗时，外部逐字节验证在计时外。
- 库入口在每个新进程内使用相同输入跑四遍，首遍编译并打包，后续三遍复用不可变计划和输入，每次独立初始化、检查、编码和传输。两引擎轮换首发，各 8 轮。分段只作定位，按包含启动、冷编译和全部输出的进程耗时判定。
- 在同一电路、入口和长度内，以同构建解释器为基线，配对收益为 1 减去各对 ORC 耗时除以基线耗时的中位数。收益必须严格高于基线的三倍中位绝对偏差除以中位数。CLI 和 V1 还要超过静态解释器及其波动带，不能把加载 LLVM 的开销从默认交付路径中抹掉。
- 至少连续两档达标才形成候选区间。独立复测需在相同档位重现。短测按最近秩 P95 比较，默认入口相对上版升幅不能超过 5% 与基线波动带中的较大者。不能以长测中末三遍的局部收益推断首次运行就应切换。没有可靠区间时保留解释器默认及显式 ORC。

## 六档之后的独立加测

首轮及复测均在 2N 过线、但未能在 N 同时过线的入口，额外重测 2N 和 4N。四遍复用选 Counter、Fifo2、Pair，常驻换输入选 Rig。沿用相同的校验、顺序平衡、计时与波动判据，各再做两轮。提前限定只扩这一次，单列结果，不改六档判定。每段都重新构造独立的复位前观测。

增加一个保守检查，单列强制 ORC 在两拍时的 P95。它用于排除全长一律切换的建议。若长测只在特定复用次数或工程上有证据，仍列出显式调用条件。默认解释器的短反馈单独与 7d.3 静态版核对。

## 复现

从仓库根运行。离线检查只需 Python 3.10+ 标准库和仓库原有示例。`--full` 会列出每个长度的原始中位数、配对收益和基线波动带。省略该开关只看结论。

```sh
python3 -m experiments.stage7d.summary_4 docs/measurements/stage-7d4 --full
python3 -m unittest discover -s experiments/stage7d -t .
```

采集环境和 [7d.3](README.md#7d3-进程内-orc) 一致。需要 Linux x86-64、Bash、Rust、LLVM 21 共享库、`llvm-config`、Python、GNU time、Git 和 taskset。可设 `LLVM_CONFIG` 选择工具链。回归另需 Icarus 和 Yosys。下列命令使用新目录，避免覆写上一次结果。正式记录使用 7d.3 已归档的静态程序作为基线。异机复现可从 `49e92d918596` 重建该程序，并传入 `--baseline` 核对当地文件摘要。候选编译器和探针代码在 `e3bd16b7cfbc` 已固定。

```sh
set -e
out="$PWD/target/stage7d4"
jit="$out/jit"
plain="$out/static"
data="$out/results"
cpu=13
triple=x86_64-unknown-linux-gnu
mkdir -p "$jit" "$plain" "$data" "$out/old"
git archive 49e92d918596 | tar -xC "$out/old"
(
    cd "$out/old"
    RUSTFLAGS='-C target-feature=+crt-static' cargo build --locked --release --target "$triple" --bin xumi
    cp "target/$triple/release/xumi" .
)
old="$out/old/xumi"
cargo build --locked --release --features llvm-orc --bin xumi --example engine_reuse
cp target/release/{xumi,examples/engine_reuse} "$jit/"
LLVM_CONFIG=/missing RUSTFLAGS='-C target-feature=+crt-static' cargo build --locked --release --target "$triple" --bin xumi
cp "target/$triple/release/xumi" "$plain/"
python3 -m experiments.stage7d.engine_errors --compiler "$jit/xumi" --standalone "$plain/xumi" --json "$data/errors.json"
python3 -m experiments.stage7d.check_orc --compiler "$jit/xumi" --standalone "$plain/xumi"
python3 -m experiments.stage7d.check_formats --baseline "$old" --compiler "$plain/xumi"
for test in check_session check_bundles widths; do
    python3 -m "experiments.stage7d.$test" --compiler "$plain/xumi"
done
```

各正式测量固定到同一可用 CPU，按机器调整 `cpu`。整轮采完再复测，勿并行争用同一核。两种构建分别记录在 `paths.json` 与 `short.json` 中。`engine_reuse` 拒绝带 `profile-replay` 插桩的构建。

```sh
for suffix in '' -repeat; do
    taskset -c "$cpu" python3 -m experiments.stage7d.engine_packed --probe "$jit/engine_reuse" --rounds 8 --csv "$data/packed$suffix.csv"
    taskset -c "$cpu" python3 -m experiments.stage7d.engine_paths --compiler "$jit/xumi" --standalone "$plain/xumi" --rounds 12 --short 102 --csv "$data/paths$suffix.csv"
done
taskset -c "$cpu" python3 -m experiments.stage7d.engine_packed --probe "$jit/engine_reuse" --short-only --rounds 102 --csv "$data/packed-short.csv"
taskset -c "$cpu" python3 -m experiments.stage7d.short --baseline "$old" --candidate "$plain/xumi" --rounds 404 --csv "$data/short.csv"
for engine in interpreter orc; do
    taskset -c "$cpu" python3 -m experiments.stage7d.long_session --compiler "$jit/xumi" --engine "$engine" --rounds 40 --csv "$data/session-$engine.csv"
done
for tag in extra extra-repeat; do
    taskset -c "$cpu" python3 -m experiments.stage7d.engine_paths --extended --compiler "$jit/xumi" --standalone "$plain/xumi" --rounds 12 --csv "$data/paths-$tag.csv"
    taskset -c "$cpu" python3 -m experiments.stage7d.engine_packed --extended --probe "$jit/engine_reuse" --rounds 8 --csv "$data/packed-$tag.csv"
done
python3 -m experiments.stage7d.summary_4 "$data" --baseline "$old" --full
```

- `engine_paths` 每轮按长度递增，在同一路径重写不同的带预期输入。V1 首次预热后每次都必须命中，额外两拍测量前插入不计时的 64 拍。写入测试文件、生成预期和外部校验在两种计时外。新进程带 `--batch-size 256`，含 GNU time 包装及完整管道接收。V1 从写入已序列化请求到读完整行响应。两者的传输格式不同，只在各自入口内配对。
- `engine_packed` 记录独立进程的 `elapsed_ns` 和最大 RSS。每遍重置状态，逐值核对、编码和写出。`run1_total_ns` 包括初始化和 ORC 打包，生成 IR、验证、优化与查找包含在首次初始化内。构建、模型和解码单列。外层总计还包括进程启动、读盘、释放与管道接收，不能将子区间重复累加。
- `session-interpreter` 和 `session-orc` 沿用 [7d.2e](README.md#7d2e-常驻编辑与重放) 的长序列，各自对照新进程。两引擎的采集分开进行，不作为交错的引擎选型数据。`errors.json` 对每一项保存请求模式、实际引擎及显式重试原因。
