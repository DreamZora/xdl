# 从 RC1 到 RC2 的性能复查

## 事前约定

只采一次共享主机双窗。常规用户启用私有核心调度组。沿用[第 82 阶段固定核环境](../stage82cpu/README.md)，窗口一在逻辑 CPU 10 测量、12 监测，窗口二互换。每窗先按原来三段各五秒的预检记录负载与 SMT，再连续监测所有项目。项目内测量与其他构建、硬件重放分开。整机负载达到 8、并行工具、同核另一线程达到 10% 或累计调度等待达到 1% 的条件均按原规则保留。共享主机的两窗对照和低干扰结论分列。采样、监测或功能缺失导致该次失败，留下部分记录和失败原因后另开目录重测。不能跨组拼窗或丢弃异常值。

- A 和 R 为同一份实际 RC1 静态程序，B 为实际 RC2 静态程序。以第 77 阶段[冻结的身份](../stage77/rc1/unified.json)核对预览和 RC1。两份独立 RC2 的源码、包和安装文件须一致。先固定四份目录的身份和探针清单，结束再复核。保留预览到 RC1 的原始[双核交付](../stage82cpu/shared/)和[事件及编辑](../stage79d/)用于历史复算，预览数据不参与本次计时。
- [交付和错误](../stage79a/README.md)核对 R6c 四格式及 netmap、N4b 双 RTL 及 map、所有文件和验证回复，以及空白、映射过期和实际 SV 不匹配时的完整诊断。每窗另测两项映射的[尾部重复键](../stage79c/)，用原有输入、错误码、标准输出和标准错误摘要。先在计时外重放原 86 个严格解析样本。交付按原边界合计多个独立进程。错误路径单列，核对 CPU 与墙钟。
- [V1 和编辑](../stage79events/README.md)对比静态包。R8 预热一条请求后计 2,048 个显式事件的常驻请求，检查完整输出和计划复用，保留首错。编辑各 101 轮，冷热完整请求从保存或提交至独立检查，核对首次、改动、诊断和修复共 21 项。常驻单进程连续 1,010 次修改。验证每条回复、重建范围和缓存命中。两个预警项为常驻改宽和新进程首错。
- [事件内核](../stage82events/README.md)比较同两修订的无插桩默认 release 示例程序，预解码后测事件推进、复制和采样，验证 R8 前缀与全程、Capture 和 Pipeline 的每个输出值以及两处错误预期中的首错。两个修订包含多项更改，不能归因于单一补丁。此项和实际包的 V1 分开。
- [F52](../../docs/language-feedback.md#f52-仿真与编译进程峰值被启动器放大) 先独立测量交付各阶段的 GNU time 最大常驻集，按 ABR、BRA、RAB 各测一轮。尾部错误和 R8 的常驻仿真也从小启动器交叉复核。V1 和编辑记录读取回复后 Linux 子进程的 VmHWM，内核程序自行读 VmHWM。普通 Python 启动的 wait4 高水位保留作诊断，不进入任何峰值判决。

每窗按 ABR 六种排列各两次，编辑按[原有 101 轮调度](../stage79events/edits.py)。沿用[第 78 阶段方向规则](../../docs/stage-78perf.md)。同轮 B 除以 A、R 几何平均，取中位数。同版噪声比为 A/R 的自然对数取绝对值后求中位数，再取指数。超过 1.10 时不裁决。低于 1/max(1.05, 噪声比)，快过两参照至少 10/12 或 81/101 次，换各自参照后同向，两窗重复，才称该时间有改善。反向判定对称。交付、尾部错误、R8 和内核分别要求墙钟与 CPU 都通过。编辑以用户看到完整核对的等待为主。交付另列原 ±5% 等效判断和第 3 到第 10 个顺序统计量区间。

P50 与 P95 逐列独立计算。12 次 P95 即最大值，尾部复查线取同版噪声比与 1.10 的较大者。编辑沿用 max(5%, 3 × MAD / P50) 附加波动。尾部超过两份基线的复查线或独立峰值超过较大基线的 1.10 倍时单列风险。双窗方向不稳、同版噪声过大、存在未排除的持续风险，均不能认定稳定改善。

## 运行与复查

复算读取传入目录中的候选记录。预览、RC1、映射首错、双窗原始数据和共用探针以发布本轮记录的 Git 修订 `2ea491a8` 为准。程序重新计算两份历史汇总，再与候选清单中的五个摘要逐项核对。

```sh
python3 -m experiments.stage83rcperf.report experiments/stage83rcperf/rc2 \
    4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11
```

从仓库根运行。需完整 Git 历史、Linux x86-64、GNU time、Rust 工具链与[固定双核](../stage82cpu/README.md)同一拓扑。传入两个真实交付目录和[新构建](../stage83build/)的两份交付目录。参数 `rev` 是新包的完整源码修订。各目录须保留实际解包文件、原包、验收记录、普通动态与 ORC 程序。编译内核探针在前，随后停止本项目的其他构建。每次用两个新目录，旧原始记录不覆盖。

```sh
set -eu
work=$(mktemp -d)
set -- --revision "$rev" --preview target/deliver/preview --rc1 target/deliver/rc \
    --candidate target/p83build/one --replica target/p83build/two --probes "$work/probes"
python3 -m experiments.stage83rcperf.manifest "$@"
python3 -m experiments.stage83rcperf "$@" --out "$work/result"
python3 -m experiments.stage83rcperf.report "$work/result" "$rev"
python3 -m unittest discover -s experiments/stage83rcperf -t .
```

`shared/manifest.json.gz` 保留两份探针的源文件摘要、工具链、程序及四份交付身份。`shared/edge.json.gz` 是解析对照，`shared/rss.json` 为独立峰值，`shared/1.json.gz` 和 `shared/2.json.gz` 保存各窗口完整记录。复算程序使用相应修订的 `git archive`、固定的原始输入、外部期望和错误回执，不需要实际候选程序。核对实际程序与套件的工作在采集前后分别执行。检查 `summary.json` 的 `packages.B` 须与外部构建报告相符。

`summary.json` 的 `verdict` 为共享主机下的判定。只有总栏 `quiet` 为真时才同时满足低干扰条件。交付 `quiet` 仅覆盖交付等待和整窗环境，总栏额外检查内核、常驻、编辑、首错与重复键等待。各项不同计时边界的原始值和同版噪声都保留，耗时为纳秒，峰值为 KiB。
