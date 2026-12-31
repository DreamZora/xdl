# 66　物理 RAM 的时序覆盖与位流回放

**三次布线的数字行为都符合已知位预期，完整器件时序仍缺证据。** 目标是 [64e](stage-64ram.md) 的双时钟历史存储，接收域每次交付记录一份本地样本。使用 HX1K-TQ144 单块 256×16 同步 `read_old` 和两根上升沿主钟。本次没有把 [65](stage-65.md) 的热重启控制加入这个工程。

## 逐项核对

| 证据 | 各布局的结果 | 验收边界 |
| --- | --- | --- |
| [管脚和主钟](stage-66route.md) | 65 个管脚、103 个 LC、3 个全局缓冲和 1 个 RAM。种子 41、42、43 均达到工具报告的发送 100 MHz、接收 50 MHz 目标 | 六条同域最慢路径都经过外围触发器使能脚，均未经过 RAM。漏写接收钟时工具可静默使用 12 MHz |
| [RAM 弧](stage-66arcs.md) | 核对 52 个相连输入的两种数据沿和 16 条读出弧。SDF 输入统一给出 100 ps 建立、0 ps 保持。按引脚读回固定器件表，写掩码最大建立值为 273.525 ps | 掩码保持值在原表也全为零。保留原始三元组，不能把零值当作最小路径的签核证据 |
| [物理路径](stage-66paths.md) | 426 条互连、67 个时钟接收脚。384 对动态起止脚中输入 117、输出 84、同域 181、跨域 2。与报告核对 8 组关键路径和 248 条详细到达 | 按库替换 RAM 弧，写入的最小建立裕量估计为 +17197.489 ps。仍缺可信最小延迟、偏斜、焊盘、部分控制脚和跨域关系的证据 |
| [解包位流回放](stage-66replay.md) | 各运行相同的 21,248 个事件。722,286 个已知输出位全部相符，改变 RAM 读模式均在事件 86 首错 | 前五个事件有 146 个未知位在模型中具体化。独立检查确认 8 条被恢复器误报的进位线有驱动。原始严格检查失败仍保留。零延迟仿真不验证物理时序 |

[写入交接](stage-66replay.md#从沿前命令到沿后结果)值得另查。405 次写均在下一个接收上升沿落到物理存储。第 390 个事件已接受一次写，第 398 个事件同步复位时才落地。逻辑合同禁止复位时接受新写，同时要求保留早先接受的写。把物理写脚在复位沿直接判错会误报。322 次块内同址读写中，321 次由旁路处理，另一次复位置零。

## 扩展包任务与结果

[显式目录](../extensions/ice40/ram/package.toml)中的 `ice40.ram` 从 1.0.0 升至 **1.1.0**。旧锁应先审查差异再重新生成。原 `map`、`inspect` 入口保留。新 [timing](../extensions/ice40/ram/timing.py) 是显式调用的外部任务。编译和解释仍使用同一个厂商独立的 `xumi`。工程工具不自动搜索相邻目录。

1. Xumi V1 生成硬件、来源、字级 RTLIL、约束和映射，和综合输入逐项比对。要求完整的主钟和顶层 I/O 预算，主钟周期须为整皮秒。只接受已支持的同步复位、上升沿和默认波形。端口名、方向、位宽、复位极性、源域及每条物理路径的发射或捕获时钟均须一致。跨钟的外部路径和组合直通暂拒绝。
2. 使用指定目录的引脚表、布局数据库和 RAM 时序表。核对 PCF 中每位对应的实际位置。根据 Xumi 主钟生成 SDC 并回查实际生效频率。I/O 预算保存在 `coverage.json`，未下发给 nextpnr 作为外部延迟。未推断两个时钟之间的相位关系。
3. 交付目录保留网表、PCF、SDC、ASC、SDF、原报告、约束、模型、路径以及摘要。`--check` 在临时目录重建并逐文件比较，保留原目录。包内任务不会自动运行独立位流回放，`functional_replay` 为 `not_run`。

| 退出码 | 结果 | 含义 |
| ---: | --- | --- |
| 3 | `incomplete` | 已知同域估计未发现违例，仍缺覆盖。即使重建一致也保留此码 |
| 1 | `violated` | 发现频率违例或负的同域建立估计。保留报告及未验项 |
| 2 | 输入或核验失败 | 包、模型、约束、布局、报告、旧交付等不符合要求，不发布新目录 |

没有把本次数据不足的情形映射成成功码。把发送周期改成 1 ns 重新布线时，33 条发送域路径均违例，最差 −3414 ps。另在固定布线上只把写使能的预算设成原报告值加 1 ps，改用器件表后变成 −165.511 ps。这是单个端点的反例，未作为新频率的布线结果。

[包级实测](../experiments/stage66/results.json) `752ecf89` 逐一重建三份布局和一份违例交付。错域、预算遗漏、非整皮秒时钟、缺脚、重复管脚、换库、非法种子、改动 SDF 或两类报告以及过期约束共 11 组均拒绝。另有逐条删弧等 426 次模型故障、42 次路径故障。各组按自身的观测对象计数。旧工程 [54](stage-54ram.md)、[60](stage-60ram.md)、[64](stage-64ram.md) 重新制锁并重建，除扩展锁和编译器摘要外，归档结果不变。

## 从仓库根复测

使用 Python 3.11+、Yosys 0.52、nextpnr-ice40 0.9-3、IceStorm、Icarus 和[同一安装前缀的器件数据](stage-66route.md)。数据未装在 `/usr/share` 时需要 `bwrap`。只运行可信的包和工具。以下正常案例期望退出码 3。

```sh
set -eu
cargo build --locked --release --bin xumi
pkg=extensions/ice40/ram
d=experiments/stage64ram
work=$(mktemp -d)
target/release/xumi --extension "$pkg" --emit extension-lock -o "$work/ram.lock"
audit_ram() {
    python3 -m xumi_tools extensions --extension "$pkg" --locked "$work/ram.lock" \
        --run ice40.ram:timing -- "$d/BufferedMeter.xum" --compiler target/release/xumi \
        --lib examples/stage64/EventQueue.xum --lib examples/stage61/Toggle.xum \
        --timing "$d/budgets.xumt" --share "$XUMI_ICE_ROOT/share" \
        --pcf experiments/stage66route/design.pcf --seed 41 --out "$work/layout" "$@"
}
for mode in build check; do
    set --
    if [ "$mode" = check ]; then set -- --check; fi
    rc=0
    audit_ram "$@" || rc=$?
    test "$rc" -eq 3
done
```

只验包级交付用 `python3 -m experiments.stage66 --compare`。同时复核 65 和 66 用下列命令，另需 OpenSTA 与 `XUMI_LIBERTY` 指定的[三角工艺库](stage-65sta.md#从仓库根复测)。[脚本](../experiments/stage65/recheck.sh)只在各项结果与预期一致时返回零，物理时序的结论仍由交付报告给出。

```sh
sh experiments/stage65/recheck.sh target/release/xumi
```
## 第 65 至 66 阶段联合回归

修订 `9f0916ff` 的[干净 Git 副本](../experiments/stage66/python.json)运行 `python3 -m experiments.stage34 --jobs 6`，610 个模块共 2,489 项测试通过，无跳过。另在 Linux x86-64 复核以下路径。

- 默认与 LLVM 21 ORC 构建分别通过 480、499 项常规 Rust 测试。两版各另跑 10 项长测，合计 490、509 项。Clippy、格式以及关闭默认特性后的核心构建检查通过。两份 release 的 SHA-256 前缀分别为 `cab4da59` 和 `92439d7d`。
- [65～66 联合脚本](../experiments/stage65/recheck.sh)通过 8 组 45 项单测并复现全部工程、映射、模型和故障归档。[63～64 联合脚本](../experiments/stage63/recheck.sh)通过 11 组 52 项单测和完整复测。单测已包含在全量 Python 计数中。另复测[工具链隔离](stage-55.md#55d-验收与复测)。
- 将扩展复制到独立的中文路径，从另一工作目录用绝对路径重新制锁和运行本页命令。种子 41 的 ASC、SDC、SDF 与原布局逐字节一致，重建检查仍给出 `incomplete`。在副本的 `arcs.py` 末尾追加换行后，原锁返回 `E_EXTENSION` 并拒绝启动任务。
