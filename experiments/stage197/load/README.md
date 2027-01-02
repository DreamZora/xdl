# 同一器件数据下，区分读包成本与硬件取舍

## 当前复验：原包 B 与表内寄存包 P2

在 GitHub Actions 手动选择 CI 的 `validation=targets`、`target_scope=load`。默认比较 [`1174888b`](https://github.com/DreamZora/xumi/tree/1174888b41472acfd27d274a590cb341ec9f2d2e413d65a69aaf3c0739890657) 与当次提交。两者分别用同一份原包 B 和修正 RAM 签名后的 P2，按[判据](stream.md)考察 4 MiB 分块读取对交付峰值和检查等待的影响。两窗各九组、每组两包三臂，共 108 次检查和 108 次计数器交付。每份交付均从镜像独立回放 24 拍。

下载 `boardless-gatemate-<运行次数>`，先看 `load/environment.json`。**包名和程序名分开读**：

- `pack=B` 是原包，`pack=P` 是 P2（`tree-sampled-2`）。[制包器](../../stage187/gm/pack.py)保留 32 个 RAM 站点，把写入和掩码极性显式写入单元与时序签名。用 [53227151553 的两份交付回执](../evidence/53227151553/products.tar.gz)锁定元数据和共用开关表身份。不能混入旧 P 的 `tree-sampled-1`。
- `arm=A,R` 是同一基线程序的两份独立副本，`arm=B` 是候选。先查 `summary.json` 各包的两窗配对结果，再看 `package-deltas.json` 的 18 行：同一窗、轮次和种子下分别按基线和候选计算 P2 减原包。基线先对每包 A/R 取几何均值再相减。正数表示 P2 需要更多时间或内存。不同包实现的硬件不同，换包差值不作代码提速率。
- `rows.jsonl` 保留各次的结果、失败和超时；回执或交付字节不同时在 `failure/error.log` 查首差。两包都要通过换脚、坏帧及恢复，才能产生两份汇总。

## 预登记 · 2027-01-01

[首轮计数器](../../../docs/stage-197-quality.md)用表内寄存与树形包 P，较原包 B 少 15 个槽，但两窗分别多等约 198、172 ms，生产进程峰值增加约 69 MiB。先分解重复成本，再决定是否修改装载路径。数据中的物理位置、引脚、模式和时序不准裁剪，不引入编译缓存。P 与 B 的切换不是代码改进，两个包各比自己的基线。

1. 用 `9db860b7c9559f03eecd5a0a1e846dcead946b1da08564731f61d3f5d81e121d` 的真实两份包，先测读取、元数据解析、完整性、站点校验、开关建图、入边索引及释放。各段在独立探针中用原函数和相同输入测量；记录常驻内存及进程高水位，不能把观测点之间的差值当成分配跟踪。两包的导线、开关数必须分别保持 1,825,443、7,003,384。P 增加 20,480 棵树与 20,480 个表内寄存模式，原始开关记录不变。确认开销后才确定优化点。
2. 沿用[上游反例](../../../docs/studies/pir-regressions.md)中的同端点开关换序、未消费配置、时序与计时边界。错序检查用[并行边和越界写](../../../tests/fabric_index.rs)。对同一站点检查固定写重复、固定写相反、与参数重合、参数内重复、跨参数及跨站点同址、首错优先、坏完整性与恢复。允许不同站点独立引用同一地址，禁止漏查未选中的站点或按输入顺序猜测无冲突。
3. 同一 CCGM1A1-FBGA324、10 MHz、[四位计数器](../../stage181/pulse_count.xum)，按[原判据](../../../docs/stage-186-bench.md)在同机执行两个串行窗口，每窗每包九组。种子 1、7、41 各三次，独立基线副本 A/R 与候选 B 轮换；包名与程序标识分列。检查每次 `device check` 的回执、`implement` 的网表、布局、报告与位流；从字节与原引脚独立恢复真实逻辑和连线，逐拍核对，交换低位与破坏帧必须报错，撤回恢复。装包及独立读回不计入生产。
4. 主项为 P 的 `device check` 隔离墙钟与生产峰值，另列 `implement` 整程与原包。指标各自判定：两窗配对节省均超过 5% 和同版波动、按种子重采样的 95% 区间下界为正、P95 不升才算该项改善。任一包整程或峰值两窗均增加超过 5% 和波动，或产物、错误、检查范围有差异，不能采用。保留所有缺失、失败或超时；这里只筛查新进程，不推算常驻、热编辑或厂家胜负。

## 复跑原轮次与分段探针

[4 MiB 分块释放](stream.md)一轮以 `1174888b` 为基线，取候选修订 `e99af101d` 的完整入口复跑。

[只计数不建图](owned.md)一轮以 `310d2fcd` 为基线，取候选修订 `1174888b` 的完整入口复跑。

按历史修订整体复跑 `targets/load`，包括工作流、制包器、原始输入与判据。首次分解 [53192779290](evidence/53192779290/revision) 取 [`e32f2905`](https://github.com/DreamZora/xumi/tree/e32f29058498f5d704fb8f184ceae329217f68ba9dd023a4bb209b9e16e58c3f)；旧包计时 [53194146316](evidence/53194146316/environment.json) 取 [`3c8f29b5`](https://github.com/DreamZora/xumi/tree/3c8f29b53665ebbd47f931da0aa2096a348cabe684033a1bd0cbbc8176f576bb)，两者的基线程序均为 `9db860b7`。仅切换基线程序不会还原旧版 P 包。

当前 `bash experiments/stage197/load/run.sh probe` 仍将[探针](probe.rs)追加到 `9db860b7` 的一次性存档，但读入的是当前 B 和 P2。它不测候选，也不复现旧数据。在两窗分别做六对读包，交换两包顺序、每次新进程。取 `probe.jsonl`，按 `window,package` 读取各段 `ns`、`rss` 和 `peak`（后两项单位 KiB）。`incoming` 只在实现时构造，不属于 `device check`；不要用各段之和推算 CLI 整程。

## 无探针生产路径

按[无板回读](../../../.github/targets/README.md#在-actions-运行)准备 CCGM1A1 的固定数据、主机工具及独立模型，运行 `bash experiments/stage197/load/run.sh`。需要完整历史、Linux x86-64、Rust 1.99.0、Python、Bubblewrap、GNU time、两个可用 CPU 及 Stage 181 的参考解码器。基线与候选用相同依赖锁，各自从源码存档执行 `cargo build --locked --release --bin xumi`，由[A/R/B 两窗入口](__main__.py)轮换运行。

- 每次分别测 `xumi device check /data` 和 `xumi implement pulse_count.toml --device-data /data --pins pins.json --seed N --out /out/design`。两条命令交替先后，每次为独立隔离进程，用 GNU time 对实际 Xumi 进程计峰值。按每次进入沙箱到进程结束计墙钟；不清除操作系统页缓存。
- `summary.json` 中 `P.windows[0].check_wall_ns` 是表内寄存包第一窗的装载命令，`P.windows[0].wall_ns` 是完整交付。时间单位 ns，峰值 KiB。`arms.baseline` 是 A/R 逐对几何均值；`change` 为负表示候选降低。
- `checks/{B,P}.json` 是实际装载回执；`products/<包>/<种子>/design` 保存每组首次交付，其余按四文件逐字节比对；`decoded` 为独立解码，`faults.json` 为两类故障及恢复。原始反例和验证入口见[首批开关与站点检查](../../../tests/fabric_configuration.rs)。

## 单独复测 64 KiB 候选的读包和建图

[未采用的 64 KiB 候选](reuse.md)取 `91dd893bc` 的完整入口复跑，基线为 `5a77f2900`。原轮次在 CLI 汇总后编译探针失败，见[结论](../../../docs/stage-197-load.md#64-kib-交付更快但超过峰值上限)。修复后的[独立探针](reuse.rs)分别用上述两份存档构建，另开新运行记录。需要完整 Git 历史、Linux /proc、两个可用 CPU、Rust 1.99.0 和 Python；`DATA_ROOT` 下已有 `ccgm1a1-fbga324` 与 `ccgm1a1-fbga324-tree-sampled`。在新的 `RUNNER_TEMP` 中执行：

```sh
mkdir "$RUNNER_TEMP/evidence"
bash experiments/stage197/load/run.sh reuse
```

该入口不制包、不运行 CLI。输出 `$RUNNER_TEMP/evidence/reuse.jsonl`， 两窗各六轮，每轮每包轮换基线和候选次序，共 48 条。按 `window,trial,package` 匹配两臂，比较各段 `ns` 和 `minor`（进程轻微缺页增量），`rss` 和 `peak` 为采样时的驻留和进程高水位，单位 KiB。`read` 只读元数据，`materialize` 包含元数据解析、身份与站点校验、开关读取和完整建图；`incoming` 建立入边索引，`release` 释放索引、图与器件。未包括求解、编码、独立回放。探针仅用于解释实际交付差异。
