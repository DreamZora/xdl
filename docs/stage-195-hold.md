# 第 195 阶段：换布点能否降低输入保持风险？

2027-01-02 UTC，起点 `6a21f35a`。在新样本运行前登记。沿用[两角整机判据](stage-189-gm-systems.md)和[上游反例](studies/pir-regressions.md)。[原始记录](../experiments/stage189/coverage/evidence/53282127025/gatemate/gm-systems/coverage.json)中 118 组有 44 组需要额外正延迟，最大 3,795 ps。周期放宽不能修同沿保持。原包为 schema 1，不支持[按名称禁用开关](stage-188.md#在同一张图上禁用开关)。本轮只改 `implement --seed`，允许位置和路由一起变，不删站点或开关。

闸机、告警各分默认、手写两组。每组复用同作业种子 1、7、41，追加 2、3、4、5、6、8、9、10、11，逐份与种子 1 核对电路、输入文件、封装、原包和时序约束。全部 48 份须经隔离生产、独立镜像回放（187 周期、373 次观察），核对实际输入选择与已知段计费。错独热、错 IOES 源必须检出并恢复。已知同域和输出建立、保持须非负，并与 OpenSTA 核对，1 ns 压力后恢复原值。失败样本保留，不替补。

每份镜像按两个速度角、各实际 IOES 选源位分别合并路径。要求所有组允许上限非负、下限不大于零，才算额外最小延迟不必为正；不将零写成模型值。按最差下限最小、最紧上限最大、种子最小排序。每组分别列基线最佳与新增最佳，仅前者到后者的最差下限严格下降才记改善，另列全部满足条件的种子。不能以共享位数变化冒充改善。保留已知同域、输出余量及最紧输入路径。负结果不代表不存在更好的布点。IOES、脉宽和板级窗口仍未验证，不作时序签核。

在 GateMate 的 `targets/195` 作业完成[基线复查](stage-189-gm-systems.md#如何复查)后：

```sh
d="$RUNNER_TEMP/evidence"
python3 -B -m experiments.stage195.hold "$XUMI" "$d/systems195" "$d/gm-systems/coverage.json" "$d/gm-hold"
```

`gm-hold/summary.json` 按原组和新增组列结果；新增样本的 `coverage.json`、`sta.json` 与同目录内各工程交付一起复核。

## 首次复跑：三个寄存器发射的布点还经过边缘回注

[作业 53315052106](https://github.com/DreamZora/xumi/actions/runs/53315052106)，[修订 b0b672f34](../experiments/stage195/hold/evidence/53315052106/revision)。[交付原件](../experiments/stage195/hold/evidence/53315052106/deliveries.tar.xz)含三份 `failure.log`、48 份正例和同作业基线，省去仿真可执行文件及重复的镜像副本。[首轮汇总](../experiments/stage195/hold/evidence/53315052106/summary.json)的 45 个可比较样本均需要额外正延迟，另外三份有逐拍行为结果却未能完成两角对照。下表为已算出下限的样本，单位 ps，不能据此推断另外三份也需要正延迟。

| 工程 / 写法 | 基线最佳（种子） | 新增最佳（种子） | 降低 |
| --- | ---: | ---: | ---: |
| 闸机 / 默认 | 2,772（1） | 2,046（4） | 726 |
| 闸机 / 手写 | 3,140（1） | 1,848（4） | 1,292 |
| 告警 / 默认 | 2,419（1） | 1,529（11） | 890 |
| 告警 / 手写 | 3,003（41） | 2,273（10） | 730 |

逐份对照 `replay/decoded.txt`、`chip/report.json` 和 `chip/circuit.json`。三份手写稿都选了 [IOES 的回注来源](stage-197-ram.md#为什么片内逻辑到输出也经过-ioes)，和输入来自 IOSEL 的情形不同。原生建立估计已标出这些缺项；原独立分析器假定只有输入才缺，未保留它们的两角报告。

| 工程 / 种子 | 块 (列,行) / 选择 1 | 开关 (源线,序号) | 缺项 |
| --- | --- | --- | --- |
| 闸机 / 11 | (62,65) / IOES2.SB_IN_05 | (1446103,4) | box.full 经支路 14、28 到四个 D 和 ready |
| 告警 / 2 | (56,65) / IOES2.SB_IN_05 | (1445443,4) | sensor.raised 到 pending |
| 告警 / 9 | (56,65) / IOES2.SB_IN_06 | (1445446,4) | sensor.raised 到 pending |

复验时保留全部位置，要求从真实解包接线找到使用中的回注选择器，反转选择断开回注后必须能区分来源，复原后重新追到原来源。按两角独立遍历核对每条受影响路径，另对照其余已知路径和输入条件。三份缺项的输入窗口仍可计算，但不能参加选优；原 48 份全有已知寄存器路径的验收未满足。若增加、减少或改变上述缺项，须重新检查原件与当前结果的差异。

## 第二次复跑：同一接收脚有两条缺时延的分支

[作业 53316794928](https://github.com/DreamZora/xumi/actions/runs/53316794928)，[修订 c6088205e](../experiments/stage195/hold/evidence/53316794928/revision)。[告警两份已单列缺项](../experiments/stage195/hold/evidence/53316794928/summary.json)；闸机手写种子 11 仍然失败。[首差](../experiments/stage195/hold/evidence/53316794928/failure.log)不是新增接收脚。原生 `timing_analysis.paths` 给出五条见证，但对[全部接线](../experiments/stage195/hold/evidence/53316794928/deliveries.tar.xz)反向遍历得到六条路径。

在 `gm-hold/toll-2/11/hand/chip` 的 `report.json` 中按 `timing_analysis.routes` 下标查线，用 `circuit.json` 查单元。两条从 `box.full.Q` 到 `box.kind.D` 的路径共用 14、16 到 LUT 15，之后分叉：

- 22、25 经 LUT 18 到 LUT 20 的 I0；这是报告选择的见证。
- 24、26 经 LUT 19 到 LUT 20 的 I1；只查见证会漏掉这支。

二者都经 42、8 到达接收脚。下一次核对从回注支路沿全部报告连线向前展开，在寄存器和输出停止；与从镜像核对后的实际接线反向遍历逐条对账，保留两条完整路序及原选见证。两条均缺时延，不合并计成一条，也不把另一发射路径可算的余量记给这两条。
