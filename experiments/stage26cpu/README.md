# 第 26 阶段 · R8 跨库与脏行重启的事前判据

输入来自本仓库修订 `7ddbd01` 的 [R8 生成器](../r8/generate.py)、[原固件](../r8/firmware/)和 [R7 缓存](../../examples/r7/WordCache.xum)。固定默认旧程序 `target/release/xumi` 的 SHA-256 为 `f163f4f81ec4898567095dcb112255d43b22291ce9fd4aa846a8453ff7ed13bb`。新程序独立指定。原固件、原设计与档案只读。无需外部处理器或新语言语义。

- 按核、运算、存储、缓存、DMA、总线、串口和系统装配拆包。顶层显式导入，两个配置物理共用除装配、缓存以外的库。同库私有成员保留短名，跨库同时覆盖默认短名和显式别名。逐实例核对旧清单与点分逻辑库的实际定义，核对全路径、复位域、源文件和四种输出。保留一条缺少必需逻辑库的失败路径。
- 原固件在 off 与 handoff 上重放。每组比较旧、新程序的完整逐事件输出，另用原有独立指令、总线、UART 及最终存储检查。要求真实的中断、253 字节 DMA 和连续三帧，不能只查 done。
- [新 RV32I ROM](dirty.S) 给同一 16 字节行的四个字写入不同值，全部读回，再由 GPIO 选择是否加载同槽异标记的行。监测提交、核到缓存及缓存到桥的请求与应答、RAM 侧 AW/W、实际写、B 各边界。用输入镜像及预设路径计算预期，独立核对重启前后读值、提交与整页读回。
- 不驱逐时，关缓存应保留全部四字。开缓存时，核已提交且能读到新值，看门狗暖重启将清空脏行，RAM 留下原四字。强制驱逐完成再启动看门狗则四字全留。设定看门狗与暖重启相隔 65 个系统沿。避免把已退休的 store 当成持久化承诺。
- 驱逐中逐次把外部复位断言置于第 1～4 次物理写的系统上升沿，另查最后一次写完成、尚未取 B 时的复位。先用无复位组确定固定沿号。切断时只保留此前写入的字，同沿写取消，未完成的冲突 load 不应退休。复位后通过 GPIO 走只读分支，顺序读出四字并报告。两钟均运行。硬件回放在同一仿真时刻先稳定复位再送时钟，参见[第 17 阶段的调度限制](../../docs/stage-17-reset.md)。
- 故意让同接口缓存漏报 dirty 并保留最早偏差，另测错绑或遗漏依赖。正常新缓存工程要经解释器、SV、Verilog、字级和位级 RTLIL 综合前后回放，逐事件覆盖所有观测脚，拒绝 X/Z 和短轨迹。只把真正跑过的配置计入硬件证据。综合仅报告通用单元，不推断器件面积及频率。

## 从仓库根复查

完整运行使用 Python 3.14.4、LLVM 21.1.8、Icarus 12.0 和 Yosys 0.52。工程解析用 Python 3.11 起内置的 tomllib。需要 Git 中的基线修订、Rust 和可执行的工具。若已有两份二进制，直接设置 `old` 和 `exe`。

```sh
set -eu
mkdir -p target
work=$(mktemp -d "$PWD/target/review26.XXXXXXXX")
mkdir "$work/old"
git archive fe1fd44 Cargo.toml Cargo.lock src build.rs examples | tar -x -C "$work/old"
cargo build --manifest-path "$work/old/Cargo.toml" --locked --release --bin xumi --target-dir "$work/base"
cargo build --locked --release --bin xumi --target-dir "$work/new"
old="$work/base/release/xumi"
exe="$work/new/release/xumi"
python3 -m unittest discover -s experiments/stage26cpu -t .
python3 -m experiments.stage26cpu --baseline "$old" --compiler "$exe" --rebuild \
  --compare experiments/stage26cpu/results.json --save "$work/full.json"
python3 -m experiments.stage26cpu.workspace --compiler "$exe" --archive "$work/full.json" \
  --compare experiments/stage26cpu/workspace.json --save "$work/projects.json" --out "$work/layouts"
```

第一条运行命令可加 `--quick` 跳过硬件回放与综合。仍会对照全部 16 对新旧导出、来源、固件、轨迹和两项故障。不加 `--rebuild` 就直接用已固定的 [ROM](dirty.hex)。完整硬件回放默认四个并行任务，可用 `--jobs 1` 串行。`--compare` 核对实测内容，允许更换工具与编译器，具体指纹应另读输出中的 `tools` 或 `compiler_sha256`。

第二条运行命令检查三层工程包，并重新执行原程序和脏行测试。保留工程时 `--out` 要指向一个尚不存在的目录。结果分别在 `layouts/original` 和 `layouts/dirty`，每个目录有 `off.toml`、`handoff.toml` 和相应的锁。运行命令参数见[工程包记录](workspace.json)中的 `args`，工作目录为对应的固件目录。仅在逻辑库布局的脏行缓存组做了四路硬件回放。

[阶段说明](../../docs/stage-26-cpu.md)给出写入、复位和读回边界。[完整档案](results.json)保留每组输入输出摘要、实际写与 B 的沿号、故障首差及综合结果。沿号和故障事件下标从零开始。

## 统一综合起点

首次回放只在新布局的 RTLIL 上先执行了 `write_verilog -noattr raw.v`。Yosys 0.52 在同一进程内继续综合时，优化结果会变化。[旧记录](prewrite.json)保存当时的工具、计数与每组事件数，完整旧记录见提交 `108b4a0`。不能用这组数值衡量库名成本。

[新入口](hardware.py)用独立进程转换综合前的回放文件。两种布局都用全新进程加载输入和检查层次，直接执行同一条综合及网表核查命令。只在统计结束后导出供 Icarus 使用的网表。每次重测都要求实际运行两阶段回放。
