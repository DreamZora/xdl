# 第 185 阶段 · 看懂九档为什么换了实现

一个资源池有 100 个可用位置，共享驱动占 40 个，复制后占 60 个。在 100 ps 的建立预算下，最坏建立裕量从 20 ps 增至 35 ps。假定其他检查都有足够余量：

- `balanced-1` 选共享。两项代价之和，前者 1.20，后者 1.25。
- `balanced-2` 选复制。平方和从 0.80 降到 0.7825。此时 `winner_minus_runner_up` 记录多占 20 个位置、该端点多出 15 ps 裕量。
- 只把复制方案的保持裕量改为 −1 ps，九档都会淘汰它。即便要求 `timing-3`，也不能用建立裕量抵销保持违例。

这是[公开判例](../experiments/stage185/policy/README.md)，不是器件实测。命令与报告的读法见[技能参考](../.agents/skills/xumi/references/profile.md)。

## 选择器接收什么

[原生选择器](../src/fabric/profile.rs)的策略修订为 `xumi-profile-v1`。`select(profile, targets, candidates)` 对同一任务的一组物理方案作决定。搜索预算、种子和执行时间不参与评分。

1. **先固定任务。** `Targets.available` 是各个互不重复的可替代资源池扣除预留和固定份额后的容量。`reference_ps` 是每个必查端点的正参考时间。身份须区分场景、角、时钟域、有效沿和检查项。建立用实际发射到捕获预算；半周期路径不能按整周期计。保持等零间隔检查要事先指定正余量尺度。
2. **逐方案核算。** `Candidate.occupied` 在每个池中计独立物理份额的并集，未用写 0。共用一个位置的 LUT 和寄存器不能分计两个位置。`slack_ps` 给各检查项最差裕量；`peak` 的依据见下文。`key` 标识物理选择，不得使用候选遍历序号。调用方负责从物理方案、原始约束与实际模型得到这些量，将不可布通、非法替换、缺弧、未约束等故障传入 `rejected`。
3. **先拒绝，再排序。** 资源池与任务不符、检查项与该方案不符、占用超限、通道利用率超出 0～1、负裕量或已有故障都会阻止评分。缺时序不能用零延迟或空目标代替。确无适用路径才允许空时序目标，此时九档都只按面积排序，报告 `timing_applicable=false`。缺少两类可比较目标、参考时间非正、空名或物理键重复属于任务错误。

### 单块 RAM 换成两块时，哪些端点必须检查？

单块实现检查这块 RAM 的各个接收端口；拆成两块后，两块都要检查。若反沿写额外引入了捕获寄存器，还得检查那些寄存器。不能让单块方案提供双块方案专有的时序端点，也不能因为已有一条路径给出裕量，就忽略到同一端点的另一条缺弧路径。

- 固定候选接口 `select` 要求所有方案覆盖完全相同的 `reference_ps`。物理映射接口 `select_mapped` 接收[时序分析](../src/fabric/timing/scenarios/report.rs)按各自电路给出的必查项 `required`、实际裕量 `slacks` 和检查缺口 `missing`。每份裕量必须与本方案必查项一一对应，`missing` 中任何一项都使方案退出。不能拿已测到的裕量反推必查项。
- 各份必查项的并集必须恰好等于 `reference_ps`，同一项在所有方案中使用完全相同的正参考时间。有适用检查的任务中，空检查集没有参选资格。
- 若各方案的端点不同，报告在每个候选下列出 `required_endpoints`。按这些键取全局 `reference_ps` 中的尺度，结合本方案的 `slack_ps` 复算时序压力。若没有这个字段，整张参考表都适用。[复测判例](../experiments/stage185/policy/mapped-endpoints.md)包括两套端点完全不相交的情形。

### 分数越小越好

每个正容量池的使用率为 `u = occupied / available`；零容量池禁止占用，且不进平均。资源压力 `A = (max(u) + mean(u)) / 2`，没有可变资源时 A 为 0。它不代表硅面积。时序压力 `T = max_i max(0, 1 − slack_ps[i] / reference_ps[i])`，由相对余量最紧的一项决定。全部计算用任意精度分数，不随本轮候选范围改变尺度。

| 方向 | 1 级 | 2 级 | 3 级 |
| --- | --- | --- | --- |
| `area` | 2A + T | 4A + T | (A, T) |
| `balanced` | A + T | A² + T² | (max(A,T), A+T) |
| `timing` | A + 2T | A + 4T | (T, A) |

在合格集合里，若另一方案两项都不差且至少一项更好，当前方案退出比较，`dominated_by` 指向优于它的方案。对剩余方案按表中代价排序，括号从左到右逐项比较；同分依次取 `max(A,T)`、`A+T`、`peak`、`key` 小者。即使两个方案的 A、T 完全相同，也要保留局部拥塞和物理选择的区别。

## 同分时怎样核对局部通道

先看 `optimization.peak_basis`。有[通道声明](stage-184-description.md#连线容量与延迟)时为 `local_channels`。每份已通过物理检查的方案从驱动脚出发，按最终配置位沿导通方向走完所有分支。共享干线在同一通道中只算一次。默认导通但没有被求解器主动选中的支线，只要驱动可达也要算；没接到任何驱动的导体则不算。

- `device_bindings.channels` 列出每个通道的区域、容量和导体索引，索引查 `device_bindings.wires`。用 `candidates[].channels.used` 除以各自容量，最大值为 `peak`。`limiting` 列出达到正峰值的所有通道。
- `channels.coverage` 分开报告器件导体总数 `device_wires`、通道覆盖的导体并集大小 `declared_wires`、实际激活数 `energized_wires` 和其中落在所列通道内的数量 `covered_energized_wires`。只对声明的通道比较局部拥塞，不能据此推断未声明区域的峰值。
- 没有通道声明时 `peak_basis=legacy_pool`。此时保留原来的全局资源池最高利用率作同分比较，不提供局部通道测量。无论哪种方式，资源池超限或配置冲突都先淘汰，不进入同分排序。

[两条等时通路](../experiments/stage185/channels/README.md)各占同池的 2/8。北路连带默认支线占 2/3，南路占 1/2，应选南路。仅断开默认支线，北路变为 1/3，应改选北路。用[独立读回测试](../tests/fabric_channels.rs)从镜像核对实际通路与输出。

## 从决定追到原因

`Selection` 返回原候选切片的下标，持久报告使用稳定键，候选按键排序。报告中的分数、参考时间与裕量用约分字符串，例如 `"3/4"` 或 `"-1"`，时间单位 ps；`score` 是按比较顺序排列的分数数组，硬失败时为 `null`。

- `winner`、`runner_up` 分别是获选与次选。两者都存在时，`decided_by` 指向第一个拉开差距的比较项；`winner_minus_runner_up` 逐池、逐共同端点列出获选减次选的非零差。两者没有共同端点时，裕量差为空，不代表两者同样快。只有一个合格方案时，`decided_by` 为 `only_eligible`，其余合格方案都被支配时为 `dominance`。
- `limiting_pool`、`limiting_endpoint` 标出限制项。按 `occupied` 对 `available`、`slack_ps` 对 `reference_ps` 复核。绝对最差裕量 `worst_slack_ps` 和已完整列出的各检查项总负裕量 `total_negative_slack_ps` 以 ps 报告；绝对最差与相对最紧的端点可能不同。
- 没有赢家时，`witness` 只从检查完整且唯一失败类别为负裕量的方案里选，先取最坏相对缺口 `T−1` 最小者，再按稳定键决胜；否则为空。它只用于排障，不可交付。选择器不补模型，也不提升调用方的时序签核等级。

[固定集测试](../tests/fabric_profiles.rs)按[预登记](../experiments/stage185/policy/README.md)核对获选、次选、精确分数、缺项、超限与恢复。实际网表、可替换布局、镜像独立回读和工程配置仍按[联合验收合同](roadmap.md#第一批并行交付)核对。
