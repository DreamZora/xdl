# 显式时钟：核对两个计数器的同时沿

从仓库根用带 LLVM ORC 的程序执行。每一行同时给出所有输入和时钟电平；第一行只建立电平历史，异步复位仍能立即生效。

```sh
d=experiments/stage141events
x=target/release/xdl
"$x" "$d/meter.xdl" --engine orc --events "$d/short.jsonl" --known-bits
```

[第一行](short.jsonl)两地都在复位，A 域同步清零尚未发生，所以 `issued.known=0`；`tail = count & 3` 已知高三位为零，`known=28`。B 域异步清零，`measured.known=15`。第二行 A 上升沿后 `issued.known=31`。去掉 `--known-bits` 后，任一位未知的输出以 `null` 表示；两种输出形式仍以相同整数或 `null` 验收。

## 复测

Linux x86-64、Rust、LLVM 21。第一条构建动态 ORC；也可换成[静态单文件](../../docs/stage-7d3.md#静态单文件构建)。隔离脚本需宿主 Python 3.11+、Bubblewrap、ldd 和 readelf，仿真本身不需要 Python。

```sh
cargo build --locked --release --features llvm-orc --bin xdl
python3 -m experiments.stage141events target/release/xdl
cargo test --locked --features llvm-orc --test orc_events --test orc_cli \
  --test storage_ports --test storage_session --test orc_width_source --test native_contracts
```

[隔离复测](__main__.py)只挂入程序、必需的动态库及测试输入，不挂入仓库。分别对照[按脉冲历史计算的模型](oracle.py)与带符号乘法模型，每题 4,096 行，检查 CLI 和 V1 冷、热响应。双钟题另查内部观测、验证前后相位、首错和离线重放，条件见[预登记](plan.md)。第二题使用 [Pe](../../examples/tiny_tpu/Pe.xdl) 和 [Mul8](../../examples/mac/Mul8.xdl) 的分层表达式，输入语义为加载新权重时仍使用旧权重计算。

## 分开测量启动和重复请求

```sh
cargo build --locked --release --features llvm-orc --example orc_events
taskset -c 12 python3 -m experiments.stage141events.measure target/release/xdl \
  target/release/examples/orc_events target/event-runs.csv
```

替换为可用逻辑核和未占用的输出路径。[采集器](measure.py)在两个窗口各做 12 轮，轮换引擎先后和工程次序；等待时间与 CPU 时间均为纳秒。每轮先用新进程跑 4,096 行，再另起 V1 连续发送两份相同输入。逐字节核对输出、引擎、重建与复用记录。

- `cli` 包括进程创建、解码、检查、回包和退出，`cli_cpu` 取子进程用户态及系统时间。V1 的 `launch` 到管道创建，`first`、`hot` 各从发请求到收齐响应。首次含剩余启动，第二次复用计划但重置全部状态。另记 `hot_cpu` 和常驻进程的 `peak_kib`。
- [Rust 探针](../../examples/orc_events.rs)对已解码输入分别记录计划首次和复用时的初始化与执行。执行包含输入校验、`event_slots`、保留每个输出值（含未知），不含读取文件、JSON、检查预期和输出。两次执行后都核对每个信号。探针使用 64 位以内的测试向量，不改变编译器位宽上限。
- [逐轮记录](timings.csv)对应动态 ORC 候选 `112c5ec8`。两窗结论见[阶段报告](../../docs/stage-141-events.md)。
