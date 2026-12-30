# 按输入、输出及中间值宽度复测 ORC

## 预登记

用[带采样使能的乘加器](accumulate.xdl)测有状态数据路径。W 位动态输入无符号相乘，2W 位加法溢出回卷。独立整数模型按有效沿更新状态；逐行核对复位、停采、最高位和跨字进位。隐式沿核对前后两个相位；显式沿第一行只建历史，从第一次有效复位开始有确定输出。每个计时请求的原生引擎名和完整响应必须与预期相符。

- W=64，含 128 位内部值：旧静态版（第 142 阶段，源码 `ce9ca516`）两个独立样本与候选静态版交错运行，检查窄路径变化。每个窗口对每轮候选与两份旧版的几何均值之比取中位数，另列两份旧版之比。若同一操作两个窗口的等待均增加超过 5% 且均超出同版波动，继续定位。
- W=512、2048，含 1024、4096 位结果：旧 ORC 必须拒绝，高位非零的结果由候选解释器、候选 ORC 分别匹配独立预期。没有旧版成功执行的耗时，不从拒绝算加速比。
- 64、512 位各 1,024 个采样点，再以时钟高低电平交替输入 2,048 个显式事件；2048 位为 256 个采样点。两个窗口分别固定一个逻辑核，各 12 轮，轮换程序起跑位置。收集新进程、常驻首次、热请求的完整等待与常驻峰值。另对隐式沿记录同源码的未插桩探针：编译、打包与执行分开，按整份目标文件字节报告 JIT 体积。

## 重放

宿主为 Linux x86-64，需 Python 3.10+、`taskset`、`/proc`，以及[静态 ORC 构建环境](../../docs/stage-7d3.md#静态单文件构建)。在旧版源码 `ce9ca516` 上单独构建或取当时静态验收包的 `kit/xdl` 作为 `old`；旧探针须在该旧版源码目录用下列相同构建参数编译。从当前仓库根运行下列命令，输出位置应尚不存在：

```sh
old=/path/to/stage142/orc/kit/xdl
prior=/path/to/stage142/target/static-orc/x86_64-unknown-linux-gnu/release/examples/engine_reuse
python3 -m experiments.stage143perf "$old"
LLVM_CONFIG=llvm-config-21 RUSTFLAGS="-C target-feature=+crt-static" \
  CARGO_PROFILE_RELEASE_STRIP=symbols cargo build --release --locked \
  --features llvm-orc --target x86_64-unknown-linux-gnu --target-dir target/static-orc \
  --bin xdl --example engine_reuse
release=target/static-orc/x86_64-unknown-linux-gnu/release
taskset -c 10,12 python3 -m experiments.stage143perf "$old" \
  --run "$prior" "$release/xdl" "$release/examples/engine_reuse" target/replay.csv
```

只传旧程序时先复现宽值拒绝并核对全部旧解释器结果和窄路径。传入 `--run` 后再用两个逻辑核各做一个串行窗口。上例的核编号可按本机调整。每轮的两个旧版请求由同一份旧程序分别启动新进程，三个程序位置循环轮换。窄路径同时比较前后版本的解释器和探针，两个引擎都检查核对过的输出。旧版探针没有目标体积字段，该列留空。

CSV 中时间均为 ns。新进程 `cli` 含启动到退出，`first` 和 `hot` 从发送常驻请求开始到收齐完整响应，首次含剩余启动开销。热请求使用同一编译计划，从初态重放同一向量文件。对应的 `*_cpu` 为子进程 CPU 时间，`hot_wait` 为调度等待。常驻峰值 `peak_kib` 在两次请求后读进程的 VmHWM。

仅 `mode=probe` 的行来自[进程内测量](../../examples/engine_reuse.rs)。`init` 为第一次实例化，ORC 含编译；`prepare` 为打包输入；`kernel` 为复用计划、全新状态的执行和采集；`convert` 为转换到统一的输出格式。解释器按名称接收输入，直接采集统一格式；ORC 使用预先打包的输入批次并先记录原生输出。两者另做逐值检查，宿主同时核对两份完整输出。JIT 目标文件 `object_bytes` 包含元数据，不是进程内存或纯指令字节数。
