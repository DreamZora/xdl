# 第 192 阶段：只换寻路工作区，逐项对照旧队列

2027-01-01 · [阶段判据](../../../docs/roadmap.md#从算法改进到厂家对照) · 起点 `b8ab4de228d66c9a0e567cd8a65fa599132eaa0a687b9497fcff4b13867651ed`。对照 [`7719ed93` 的 search.rs](https://github.com/DreamZora/xumi/blob/7719ed931b453e9d2beccb9a683c404fd8a7df31e9726f6f5baa3cd39e61e807/src/fabric/pnr/search.rs)，两版采用当前同一整网和支路协商逻辑。

## 先固定顺序和错误

[首次支路消融](../../../docs/stage-192-routing.md#哪些工作在重复)中，CCGM1A1 掩码 RAM 的种子 1 访问 23,480,954 条边，出队 6,094,241 次。当前所有队列项是由整数代价、两倍线号加极性组成的二元组。首次到达的等价前驱不得被同分替换；正反向最低代价相等时仍先走正向。若改变遍历次序，有可能连通且总费用相同却改变位图和时序。因此本项只减少维护优先级和访问占用数据的代价，不改图、代价、协商和重试上限。

- 在同一代价内乱序加入两个极性和多个导体，出队须按状态升序。交替入队、窥视和出队，与原 `BinaryHeap<Reverse<(u64, usize)>>` 逐项相等。过期项仍出队并计数，不允许改成每个导体只保留一项。
- 用 63、64、65 和超过 32 位的代价检查窗口边界、跳过空窗、同一绝对代价同时来自近窗和远队列。窗口未排空时清理；新一轮从代价零开始，不得带入旧项。复用距离表时，旧搜索的低代价不能阻挡本次更高代价；临近标记上限后须完整失效再恢复。代价上界只约束内部表示，不截短器件描述。
- 两条同长三跳路径，正向先列高线号，反向按入边表保留原顺序。两种算法均应先选低线号中点；移去该出口后只剩另一条，阻断两条时应拒绝，恢复后回到原镜像。另用配置冲突、扇出共享、反相和跨区重布的原判例复查。[上游风险](../../../docs/studies/pir-regressions.md)中 RapidWright 的遗漏中间弧与本项不同：不重建保留树，不能合并并行开关或删掉配置核对；仅已知距离不会严格改善时才可跳过后续边费用检查。

## 真实负载和判断条件

沿用[路由计时题面](../router/timing.md)：HX8K-CT256 双路计数与 CCGM1A1-FBGA324 掩码 RAM，Linux Actions 每族一台主机。A、R 两个独立程序副本采用上述旧 `search.rs`；B 为当前程序，其他源码、锁、优化等级、数据、引脚和约束相同。每窗九轮，种子 1、7、41 各三次，程序轮转首中末。旧默认整网和单线程支路分开比较，不能把支路协商方式改变当作队列收益。

主项为已建好入边索引的放置和寻路，包含重试；另列含索引时间。两窗分别按[原门槛](../../../docs/stage-186-bench.md)判定：配对节省超过 5% 和同版波动，按种子分层重采样的 95% 区间下界为正且 P95 不升。整网整程用实际隔离命令，另查 CPU 和实际生产进程峰值。支路整程仅取每窗前三轮、每种子一组作观察。逐次核对同算法、同种子交付的网表、布局、镜像、约束和时序；支路还要对照每个计数。分段探针从真实电路重跑求解，实际六份镜像交由独立读取器恢复行为。超时、首差、缺失或失败不判胜。不推断热编辑、器件时序签核、实板或厂家胜负。

## 在 Actions 复跑

在 Linux x86-64、Rust 1.99.0、Python 3.11+ 的运行器上先按[原生回读](../../../.github/targets/README.md#原生镜像的数据与解码判据)准备本族独立工具与器件数据，另需两个可用 CPU、GNU time、jq、bubblewrap、ldd 和完整 Git 历史。令 `FAMILY` 为 `ice40` 或 `gatemate`；`DATA_ROOT` 指向包含 `SOURCES` 和器件目录的根；构建与输出目录须是新的。

```sh
cargo test --locked --lib fabric::pnr::search
cargo test --locked --test fabric_queue --test fabric_pnr --test fabric_router
bash experiments/stage192/queue/build.sh "$RUNNER_TEMP/pir192-queue"
python3 -B -m experiments.stage192.queue --build "$RUNNER_TEMP/pir192-queue" \
  --family "$FAMILY" --data-root "$DATA_ROOT" --out "$RUNNER_TEMP/evidence/queue"
```

[构建](build.sh)只替换 A、R 的队列与距离工作区所在的 `search.rs`。B 是原样候选。新增子模块只有 B 调用。[调度器](__main__.py)复用[独立分段探针](../../../tests/fabric_router_probe.rs)与[镜像回放](../router/replay.py)。每族每种算法两窗各九轮，A、R、B 分别重跑每次分段探针，合计 108 次。整网每次另起进程走默认命令；支路每窗前三轮用 `--solver branch --threads 1`，合计 72 次隔离交付。

- `environment.json` 按实际构建记录修订、工具及环境；`rows.jsonl` 保留每次探针和已有的完整命令结果。探针在计时后检查电路、布局和镜像。`full_delivery=false` 的支路样本只重跑探针，不计入 CLI。
- `products/<算法>/<种子>/` 保留第一份通过产物；同组其余交付应字节一致。先读 `replay.log` 与 `checks.json` 核对每族 6 份实际镜像、数字行为和时序覆盖。没有完整原件不判通过。
- `summary.json` 分 `negotiated` 与 `branch`。分别看 `indexed_route_ns`（放置与寻路）和 `pnr_ns`（还含索引），不能相加。整网的 `wall_ns`、`cpu_ns`、`peak_kib` 是直接启动程序的等待、CPU 和峰值。读数变化为候选相对两基线几何均值的配对变化，负数表示降低。

实现和边界见[寻路队列](../../../docs/stage-192-queue.md)。
