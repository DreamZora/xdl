# 正反向搜索在同一个状态相遇时，能否少读一张表？

2027-01-02 UTC · 第 192、197 阶段 · [起点 `b7b966bc`](https://github.com/DreamZora/xumi/tree/b7b966bcffbf00d312807939f002079ffbf3a8f4f9e88bece605287024b74e36)

[上次尝试](../../../docs/stage-192-queue.md#选择位争用保留原计数查询)没有证明额外的配置极性缓存能缩短搜索。这次不改配置查询。CCGM1A1 掩码 RAM 的单线程支路在种子 1 [访问 21,434,178 条候选边](evidence/53221562204/gatemate/rows.jsonl)。每次成功更新较短的路径后，双向搜索还要去另一张表查同一状态能否相遇。正反向各自需要 2 × 1,825,443 条 8 字节记录，两张表合计 55.71 MiB。这个数字不含队列、长记录及其他数据。

**候选**：按「导线、极性」把两个方向的记录放在一起，每个方向仍各留一份标签和前驱。两边搜索同步换轮，前驱、例外表和优先级仍按方向独立。反向未到达该状态时不构造无效的合计代价。目标是降低成功更新后检查另一方向的访问代价。反例是仅从接收端反向搜的大树：不查交点就不能直接受益，且相邻状态间距变大；因此连同这类输入一并计时，不能仅用数组排列推断加速。

## 旧故障及独立预期

- [VPR #3164](https://github.com/verilog-to-routing/vtr-verilog-to-routing/pull/3164) 指出相同端点不保证开关编号一致。沿用[紧凑记录试验](workspace.md#先排除三类错误)的平行开关 255/256，增加同一奇相状态被两侧同时更新的情况。两端都使用超出短记录容量的前驱或代价，缩短一侧后另一侧仍须保留原值。从交点往两边回溯分别得到实际的输入、输出开关；不能混用方向或相位。
- [RapidWright #1412](https://github.com/Xilinx/RapidWright/pull/1412) 通过树路径恢复中间弧。这里不改变树的恢复或撤销算法；保留[共享干线的 64 个接收点](../../../tests/fabric_router.rs)和冲突修复。上一轮两端都到达的状态在新一轮必须失效，强制轮号溢出也要清掉同一状态两端的短记录和例外。两端只在同一极性相遇，过期项仍出队计数。
- 沿用[同价三跳路径](../../../tests/fabric_queue.rs)预期 `54 → a8 → 拒绝 → 54`。出队顺序、原有严格改善比较、堵塞历史和搜索预算不变；同一输入在相同算法和种子下，网表、布线、镜像、资源、时序与支路工作量均须相同，保留未建模与未约束项。原低成本记录和溢出路径都不能忽略。

## 筛查与采用

手动 Actions 选 `validation=pir` 复核搜索及传输合同，选 `validation=physical-kits` 复查解包程序、技能与独立镜像。性能另用 `validation=targets`、`target_scope=locality`。沿用[两窗工作区消融](README.md#独立测量寻路工作区)的 HX8K-CT256 双路计数、CCGM1A1-FBGA324 掩码 RAM、默认整网和单线程、双线程支路，完整启动每族 162 次，分段探针同数。对两种求解器和三种子各六份真实交付作独立回放，不按等价副本重复计数。A/R 只换回起点的 `src/fabric/pnr/search.rs`，B 为当前交付。既有 `queue` 和 `workspace` 比较基线不变。

主项为 CCGM1A1 整网的已建索引放置和寻路 `indexed_route_ns`。同机两窗，每窗九轮，同种子 1、7、41 各三轮；配对节省均须超过 5% 和同版波动，分种子重采样的 95% 区间下界为正，P95 不升且无新增失败。两族三种调度逐项另查含索引耗时、完整墙钟、CPU 与峰值；若任一调度的搜索、含索引总时间、完整等待或峰值跨窗超线退化，或主项未达到采用线，则不切换到候选。这里只测试新进程，不能外推热编辑、全器件时序或厂家速度。

复跑沿用[环境和依赖](README.md#在-actions-复跑)；复核者可从两族的 `environment.json` 确认程序与基线身份，`rows.jsonl` 追溯原始工作量与时间，`checks.json` 查硬件回放。

```sh
bash experiments/stage192/queue/build.sh "$RUNNER_TEMP/pir192-locality" locality
python3 -B -m experiments.stage192.queue --build "$RUNNER_TEMP/pir192-locality" \
    --family "$FAMILY" --data-root "$DATA_ROOT" --out "$RUNNER_TEMP/evidence/locality" --locality
```
