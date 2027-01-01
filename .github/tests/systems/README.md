# 双构建工程验收

在 [CI](../../workflows/ci.yml) 手动选择 `validation=systems`。[工程验收](../../workflows/systems.yml)仅在显式请求时运行，要求完整 Git 历史，使用 Ubuntu 26.04 x86-64 运行器。运行前按 [N5 取数条件](../../../experiments/n5/README.md#复测)核对上游许可；此任务会下载锁定的上游归档，在临时运行器的 `target/n5` 准备输入。归档不符、缺少真实输入或超时均须失败，不换小题。

同一修订、同一台机器安装一次依赖，依次构建普通版和静态 LLVM ORC 版，避免两轮链接争用内存。两套程序先分别完成[解包与隔离检查](../../../experiments/stage136delivery/README.md)，再直接使用各自的 `kit/xumi`。预期与拒绝条件如下：

| 组 | 入口与判据 |
| --- | --- |
| 176、179、180 | [实例草稿](../../../experiments/stage176/README.md)和双探头、[采集与写回](../../../experiments/stage179/README.md)、[下游层次 SV](../../../experiments/stage180/README.md)都传入两套程序，误改、握手偏差及过期交付分别拒绝。179 的器件对照另选 `validation=targets`、`target_scope=179`。 |
| 177、178 | 两套程序分别复验[首差和外部波形](../../../experiments/stage177/MEASURE.md)、[时钟反馈与原频分频灯](../../../experiments/stage178/README.md)。波形采集成本只用普通版在其他任务退出后测量；不同产物不计算加速比。 |
| 182 | [千实例、三钟遥测和 N5](../../../experiments/stage182/systems.md)对照新进程和独立预期，分别检查两个引擎。验收不分发任何上游文件、生成的激励或返回轨迹，只记录程序输出的统计报告。 |

`validation=183` 仅用于[冻结后公开的独立题](../../../experiments/through183/README.md)。必须同时通过双程序迁移、故障和恢复、静态 ORC 复查。器件证据和 72 次独立修改分别验收，不能从本入口推断通过。

Actions 仅保存本次验收的修订、两套解包记录、分组小报告和独立题指定的故障证据，不上传程序包。执行失败时可以下载已产生的部分结果，须结合对应步骤的退出状态判断；缺件、未执行和步骤失败均不能按成功签收。

在 `scope=183` 中，两套解包程序还分别执行[原生镜像对照](../../../experiments/through183/delivery.md#两套实际解包程序的原生位流)。宿主从相同数据修订独立制包后，在隔离目录重新生成并逐字节核对 24 对交付。查看 `images.json`。这一步检查两个程序及已解码基准的一致性；实际独立反解在 [targets 工作流](../../targets/README.md)。

## 物理实现回归与保留题

- `validation=196` 对照[已公开的原始两题](../../../docs/stage-196-independent.md)复跑普通版、静态 ORC 版，查看附件 `paired-196-<尝试号>` 中的 `196/summary.json`。另一步[复跑已收卷的 72 份修改和原始错稿](../../../experiments/stage196ai/REPLAY.md)，查 `ai196-replay.json`。首次失败原件单列，重放不计新样本。
- 同一项 `validation=196` 另复跑[第二次开题的工程](../../../docs/stage-196-fresh.md)。查 `196-fresh/summary.json` 中的本次受测修订和 `scope=public_regression`，不能把历史冻结点当作当前成绩。首次原件与当前回归都保留原清单、参考时钟和测试输入。
- `validation=holdout` 专给[另封的九档工程](../../../experiments/stage196/reserve/policy/README.md)。候选冻结后，由独立作者在受测分支加入 `experiments.stage196.reserve.policy`，参数同公开题，输出到 `196-policy/`。用该分支手动派发。检查 `paired-holdout-<尝试号>` 内的实际修订、两套解包记录和 `196-policy/summary.json`。不提供题库时此项会失败，不回退到公开题。
