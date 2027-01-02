# GateMate：整机的早晚时序与仍缺的真实弧

2027-01-02 UTC · 起点 `310d2fcd` · [第 195 阶段整机](stage-195-systems.md) · [计数器与 RAM 原判据](stage-189-coverage.md) · [上游风险](studies/pir-regressions.md)

## 先固定判据

[已归档的整机](../experiments/stage195/compare/evidence/53212983206/gatemate/summary.json)只有理想时钟下的建立估计。此前对计数器和掩码 RAM 的 180 项复查不含这两个工程，不含输出预算。使用本轮同次交付的 CCGM1A1-FBGA324 原包、镜像、接线、实际 `window.xumt` 和工程配置，核实以下边界：

- 闸机与告警，各跑默认、手写方程及种子 1、7、41，必须先通过逐拍行为与位流独立回放。共 12 份正例，每份时钟周期 100,000 ps，输入相对上升沿为 50..100 ps，输出为 0..100 ps。按实际配置、上升沿触发器和物理位置分别验 `best_spd` 和 `worst_spd`；模型来自 [Peppercorn 1.15](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)。不得套用另一速度角的时延。
- 每角从时钟脚到四个发射或捕获寄存器检查传播时钟。对这四个 D 和五个物理输出脚，要求从寄存器发射的路径逐项复查建立和保持。每项的最差值由独立遍历与原生 `analyze_bound` 对账，再与 [OpenSTA](https://opensta.readthedocs.io/en/latest/Commands/) 检查。若完整，应有 192 项同域与 240 项输出。输出建立余量为周期减 100 ps、最晚发射时钟与最晚数据，保持余量为最早时钟加最早数据，含所选输出单元。只在分析器间比较时容许 0.1 ps 舍入；缩到 1 ns 后建立余量减 99,000 ps，保持不变，恢复须复现。
- 依据同修订原理图，闸机至少 11 项输入见证，告警至少 15 项；另各有一条 `go → ready` 直通。每一路从真实输入 IOES 开始，依镜像恢复实际选中来源。即使 `ready` 的寄存器支路可计算，直通分支仍须报缺。高低脉宽均缺，不得用 50% 占空比替代要求。仅删一个角的已知保持要求、改错输入级数或 IOES 来源，必须检出并恢复；不得减少缺口分母换取通过。若发现新缺项，记录实际首次偏差，不更换布局。
- [DS1001 2026-12 表 2.75、2.76](https://colognechip.com/docs/ds1001-gatemate1-datasheet-latest.pdf#page=124)给 GLB0 到大交换盒的四边位置和平面 1、5、9。对照公开数据库的实际源、方向和类别，另分开查 IOSEL、RAM 时钟抽头。错平面或给 RAM 借用 IOSEL 或大交换盒的类时延必须能被检出。存在布线资料差异时单列，不强行解释成同一条边。

## 为什么保留缺项

[Peppercorn #11](https://github.com/YosysHQ/prjpeppercorn/pull/11) 记录了仅部分传播段带有总延迟的模型。[厂商意见对应的修订](https://github.com/YosysHQ/prjpeppercorn/commit/18f6c40e62f861be8662b05555ff783fa584df16)明确长线驱动和 OM 的计费范围，却未给 [IOES 的两种接法](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3793-L3799) 同样的保证。旧的边缘数组[已不展开](https://github.com/YosysHQ/prjpeppercorn/commit/94b7d3f8b92e49ff820b752d6cb90ad8e426ccc5)，不能依数组形状把记录补给 IOES。回注选择 1 的实际例子见[掩码 RAM](stage-197-ram.md#为什么片内逻辑到输出也经过-ioes)。

截至本次登记，公开的 [Peppercorn 1.15](https://github.com/YosysHQ/prjpeppercorn/releases/tag/v1.15) 与[当前锁定修订](https://github.com/YosysHQ/prjpeppercorn/commits/c9fbd13c7d671a41285d2cc176842a601611ea3e/)没有支撑补齐这些项的新字段。[nextpnr 从锁定版至 cfd6d57b](https://github.com/YosysHQ/nextpnr/compare/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6...cfd6d57b3b8bb533c5b0794bd06dfc1dbd12e5f8)未改 GateMate。[IOSEL FF 借用 CPE 时序](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/delay.cc#L634-L675)不适用于本次无寄存器的输入和输出焊盘。两角的已知路径是相同设备数据在不同分析器下的复核；不能据此认定有实测硅时延、完整外部时序或已获准九档交付。

## 未知 IOES 的约束反推

不将空值补零。对每条穿过恰好一个未计费 IOES 的输入路径，单独合计其余已知弧，原始 IOSEL 取镜像实际选择的 IN1 或 IN2。以接收时钟的早晚插入为 Cmin、Cmax，已知数据早晚为 Dmin、Dmax，要求余下未知量满足：

- 最迟增加量 ≤ 100,000 + Cmin − setup − Dmax − 100 ps；
- 最早增加量 ≥ Cmax + hold − Dmin − 50 ps。

对直通，Cmin、Cmax 均为外部参考零点；输出端计入工程 100 ps/0 ps 预算。共享同一选源位的路径取允许最迟增加量的最小值、所需最早增加量的最大值。负下限保留，不等于实际时延为零。例如 Cmin=5、Cmax=20、Dmin=11、Dmax=49、setup=12、hold=−1，预期上限 99,844 ps、下限 −42 ps。穷举时用反向计算与刚超出 1 ps 的反例核对边界。对脉宽也只报告 50,000 ps 减同端点时钟插入不确定度后还可容纳的最低脉宽要求，真实要求仍未知。均为给定其余上游模型和工程负载下的条件，不是对缺少硅数据的估计。

## 如何复查

在 `targets` 的 GateMate 环境用 `target_scope=195`，先完成同修订的原包整机回放。沿用该作业的 Rust、Peppercorn 与板级输入，宿主另装 OpenSTA，输出目录不得已存在。

```sh
d="$RUNNER_TEMP/evidence"
bash experiments/stage189/coverage/gm_systems.sh "$d/systems195" "$d/gm-systems"
```

- [coverage.json](../experiments/stage189/coverage/gm_systems.py)：`runs[].controls.input_taps` 将输入开关映射到镜像选择位、实际 IOSEL 和路由序号。每角 `ioes_conditions` 给这些位对应的路径、已知小计和剩余预算。按 `pulse_requirement_ceiling_ps` 找各触发器可容纳的要求上界。输入的外部窗口来自工程，不是板级测量。
- [bound.json](../experiments/stage189/coverage/bound.rs)：复核原始位置和选中路径，再用实际工程重建时钟与端口约束。每角 `internal`、`outputs` 列出寄存器发射的余量，`missing_io` 按源和接收端保留输入及直通，`all_missing_checks` 另含脉宽检查。使用宿主同修订的原生时序库；不向原包写回或生成另一份镜像。
- [sta.json](../experiments/stage189/coverage/sta.py)：从物理弧建早晚 Liberty，焊盘单独建输出缓冲。只取寄存器发射的路径；`measured`、`stressed` 为 100 ns、1 ns 结果。原计数器和 RAM 走 `target_scope=native`，不传 `--systems`。

[时钟抽头核对](../experiments/stage189/coverage/gm_clock.py)只覆盖 GLB0 到大交换盒的 1,776 个方向与平面组合、162 个 IOSEL 和 32 个 RAM 时钟入口，另核对表 2.76 的 64 个 CPE 位置。[上游直连写法仅见注释](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4292-L4305)。现有[内存接线](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4405-L4413)分别给出 GLB0 → RAM.CLOCK1 和 RAM.CLOCKA[1]/CLOCKB[1] → CPE.RAM_I1/I2。后者的桥接时延不能当作前者的抽头时延，也不能凭目的位置推断中间段。其他边缘选择器不在此清单内。

## 复跑结果：不能把 IOES 记作 0 ps

2027-01-02 UTC，[修订 `7113d354`](https://github.com/DreamZora/xumi/tree/7113d354bc663a86008763b8b1fbbead100fb85c8a9c8362d09dca1b04a6220e) 的 [195 作业](https://github.com/DreamZora/xumi/actions/runs/53282127025/job/165007022441)先完成[整机回放](../experiments/stage189/coverage/evidence/53282127025/gatemate/systems195/summary.json)，再复核其中 12 份[正例镜像、接线及输入](../experiments/stage189/coverage/evidence/53282127025/gatemate/deliveries.tar.xz)。每份 187 周期、373 次观察。恢复用的另两份、两份故障、18 次九档拒绝不重复计入时序样本。

**已知 432 项，仍缺 864 项。** 在 1,296 项[原生计算](../experiments/stage189/coverage/evidence/53282127025/gatemate/gm-systems/bound.json)里，192 项同域、240 项输出可与[独立遍历](../experiments/stage189/coverage/evidence/53282127025/gatemate/gm-systems/coverage.json)和 [OpenSTA 2.0.17](../experiments/stage189/coverage/evidence/53282127025/gatemate/gm-systems/sta.json)逐项对照。前两者一致，OpenSTA 最大绝对差约 0.01343 ps。以下是每个工程六份镜像中，各类已知余量的最小值，单位 ps。不同列可能来自不同种子或方程。

| 工程 | 角 | 同域建立 | 同域保持 | 输出建立 | 输出保持 |
| --- | --- | ---: | ---: | ---: | ---: |
| 闸机 | best_spd | 88,859 | 2,907 | 89,892 | 6,060 |
| 闸机 | worst_spd | 80,155 | 4,935 | 82,758 | 10,540 |
| 告警 | best_spd | 88,148 | 3,356 | 89,950 | 5,968 |
| 告警 | worst_spd | 78,981 | 6,102 | 83,170 | 10,317 |

缩至 1 ns 后，216 项建立均为负，余量从 −20,019 到 −5,433 ps；216 项保持未变。恢复 100 ns 后全部复现。每份镜像各删一次最佳角保持要求，另一角不变，删改处失去数值，恢复后报告相同。独热和 IOES 误选每份各检出一次。

**保持风险来自输入短路径。** 624 项输入及 48 项直通检查缺余量。114 条从实际输入出发的物理接收支路里，100 条来自 IN1，14 条来自 IN2。按每份镜像的选择位合并，再分角统计，118 组中有 44 组要求未计入部分贡献正的最小延时，涉及全部 12 份镜像。不能靠拉长周期解决同沿保持。

以闸机默认方程、种子 7、`worst_spd` 为例，`rst` 从 `IO_EB_B0` 经 IN1 选中位 4,822,360。到 `box.kind.D` 的已知数据为 3,996..4,962 ps，捕获时钟为 7,281..8,067 ps，保持要求 −226 ps。按工程输入最早 50 ps 算，余下最小延时至少要 **8,067 − 226 − 3,996 − 50 = 3,795 ps**。同位到 `box.full.D` 还约束了最迟增加量，合并后上限 98,677 ps。若将未知段置零，第一条路径保持余量就是 −3,795 ps。这里算出的是缺失模型需要满足的条件，尚不能断定实物是否违例；仍需确认 IOES 与缓冲、延迟链的计费边界，以及实际输入相对板级时钟的窗口。

另外 192 项缺高低脉宽要求。大交换盒、IOSEL 的两个类别本轮恰好都为 130 / 220 ps（最佳 / 最坏），RAM 到 CPE 桥接为 118 / 200 ps。错平面及三种误借时延均被拒绝并恢复。32 个 RAM 时钟入口仍缺时延数据，不能套用这些数值。两工程的时序均为 `incomplete`，没有获得九档时序资格。

### 原组保持原判据

同修订的 [native 作业](https://github.com/DreamZora/xumi/actions/runs/53282131031/job/165007034030)用[六份计数器和 RAM 交付](../experiments/stage189/coverage/evidence/53282131031/gatemate/deliveries.tar.xz)复验。[覆盖记录](../experiments/stage189/coverage/evidence/53282131031/gatemate/stage189-coverage.json)、[原生分析](../experiments/stage189/coverage/evidence/53282131031/gatemate/stage189-bound.json)与 [OpenSTA 结果](../experiments/stage189/coverage/evidence/53282131031/gatemate/stage189-sta.json)除顶层 `revision` 外分别与[上轮原件](../experiments/stage189/coverage/evidence/53184742594/gatemate)一致。180 项已知余量最大绝对差 0.01467 ps；其中 120 项同时保留缺失支路。不能将同一接收脚上另一条已知支路的数值当作跨 RAM 路径的余量。
