# XC7 追加判据：逻辑配额不决定哪些位置接通

基线 `43051ffc`。保留[原始料号判据](plan.md)与[两个瓦片的位序和开关判据](xc7-plan.md)。仍只编制同一个内部观察窗，不增加虚构的引脚或外围。新增操作均用手动 Actions `validation=pir`。

## 位置、配额与局部搜索

- [AMD UG474 表 1 注 2](https://docs.amd.com/r/en-US/ug474_7Series_CLB/7-Series-FPGA-CLB-Resources?contentId=tirdSQuWvngmLJiyt9ARvw)将 35T 的 5,200 个 slice 规定为 LUT 与 FF 容量的折算数。[AMD 支持答复](https://adaptivesupport.amd.com/s/question/0D52E00006hpJtNSAU/device-view-is-not-showing-proper-for-different-parts-of-artix-7-family?language=en_US)说明限制的是逻辑资源总数，不能反推固定禁用 2,950 个位置。按[同一 X-Ray 修订](plan.md)，核对 `xc7a35tcpg236-1` 的 IDCODE、`xc7a35t` 到 `xc7a50t` 的共享映射，清点网格中 5,750 个 SLICEL、2,400 个 SLICEM、120 个 DSP48E1、75 个 RAMBFIFO36E1。另按 [DS180 表 4](https://docs.amd.com/api/khub/documents/2LByHkO~nSZXcei2D55fTg/content#page=3) 分列 35T 的 20,800 个 LUT、41,600 个 FF、90 个 DSP 和 50 个整块 36 Kb RAM。报告明确区分网格位置与逻辑上限，不据此推断所有位置都可用。
- 观察窗只投影 O6：同一 `xc7a35t_lut6` 池含 20,800 份，八个逻辑单元分别占一个独立资源和一份配额。不能把每条走线也算作 LUT。使用旧包的空池、错借 50T 的 32,600 份、漏收 X1.D 均须定位并拒绝；按原声明复核。两张表合用一处等其他模式尚未建模。
- 原生联合搜索：一个值为 1 的 LUT 驱动另一个 LUT 的 I2（物理输入 3），后者只反转该位。八个允许的有序位置对由上轮 X-Ray 开关表独立给出：X0.A 接 X1.A/B，X0.D 接 X1.C/D，反向对称。X0.A → X1.A 还须核对位 1、129、257、321 和清 193。只改剩余额度，模拟窗外预占 20,798 或 20,799 份；剩两份保留八解，剩一份搜索和独立复查都应以配额不足拒绝，恢复后还须得到原集合。这是内部映射压力试验，未布局窗外电路。

## 同名 RC 不代表同一节点

[上游补齐提议](https://github.com/f4pga/prjxray-db/pull/16)尚未逐位置确认。沿 [tileconn](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L400767-L400783) 和实际网格坐标分别检查：

- `LIOI3_X0Y127` 的 RC0/1 与 `LIOI3_X0Y125` 的 RC2/3 成对同线。对当前表投影盲加 RC0/1 的 `always` 后，两根共线各出现两个不同的 BYP 上游，不能当作单驱动。撤掉臆测后只剩已登记来源。
- `LIOI3_X0Y125` 的 RC0/1 与 `HCLK_IOI3_X1Y130` 的 IMUX0/1 同线；RC2/3 对应另一侧 `LIOI3_X0Y123` 与 IMUX2/3。保留已有缺项及空延迟，检查不得把共线或下游选择位当作 RC0/1 无条件导通的证据。
