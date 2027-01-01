# CCGM1A1 树形逻辑：公开判例

2027-01-01，起点 `31237d12`。按[第 187 阶段](../../../docs/roadmap.md#让描述覆盖异构资源)
核对一个问题：在相同工作量下，使用实际的两级表树，能否减少从镜像中数出的物理位置？

## 实现前登记

[第 181 阶段](../../../docs/stage-181.md)每个逻辑 CPE 只用一张 LUT2，另一叶闲置，根透传。
[配置定义](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/TileBitDatabase.cpp#L132-L183)
和[原始 CPE_L2T4 模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v#L166-L205)
表明两张 LUT2 可以各送一位到根 LUT2，下半树再经 L20 透传。四个输入不代表任意 16 行方程都能放下。

- **同设计比较。** 固定 [tree_gate](tree_gate.xum)、[10 MHz 时钟](tree_gate.xumt)、[FBGA324 引脚](pins.json)
  和种子 1。同一程序分别读 181 原包和新包，各自生成镜像；新包不读工程、引脚或布线。
  穷举 `dcba` 从 0 至 15，结果为 1 的行是 2、3、5、6、8、9、10、11、12、14。
  [独立测试台](bench.v)核对每个上升沿后与下一沿前的值，首次上升沿前不假设初值。
- **拒绝旧结果。** 基线须有三个逻辑 CPE，新包恰有一个，两个叶表都使用两个输入、根使用两个叶；
  另有不变的一个触发器和一个输出桥。按坐标去重，计入桥接后也必须减少。镜像用 gmunpack 和独立原始
  连接表恢复，以原始单元模型运行，不能依靠布局或生产网表推断行为。
- **错误定位与恢复。** 只将根 XOR 改为 OR，新预期为 `16'hffec`，旧预期在第 7 行沿后首次失败。
  交换 a、b 位置后新引脚表应通过，旧表在第 1 行沿后首次失败。删去一个物理参数行，器件数据加载应拒绝，
  不交付残包。还原后重做生产和回放，镜像须和原新包结果逐字节一致。
- **不可分解的反例。** 四个输入中恰有两个为 1 时输出 1。任意一对输入按其中 1 的数量有三种不同余函数，
  一个叶只能给出一位，不能压入一个双叶树。另在异构叶尺寸和非连续输入分组上核对独立求值。
- **上游风险。** [nextpnr #1615](https://github.com/YosysHQ/nextpnr/issues/1615) 说明反相路径限制，
  [配置器](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/bitstream.cc#L307-L433)
  处理路径极性。这是架构条件。这里沿用原生路由终点同相与逐输入反查；错分组或错极性须在真值回放检出。
  [共用配置冲突](../../../docs/studies/pir-regressions.md)要求不允许另一逻辑或桥接抢占同一树；
  这里保留整颗 CPE 的排他占用，不验证两个半块同时打包。

公开试验走 GitHub Actions。估算的最大时延不代替早晚角，板级行为为 `not_run`。
