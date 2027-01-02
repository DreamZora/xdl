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
