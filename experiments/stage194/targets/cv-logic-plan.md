# Cyclone V：共享两个输入，分别恢复同一 ALM 的两半真值

在 `95c5cc45` 上只换数据。沿用[公开输入锁](plan.md)的 5CSEBA6U23I7 → se120b → SX120F、I7、U23 和 [Mistral 665cb3c2](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4)。原扇区钟题不变。验收端读上游表，不能给生产程序补语义或路径。使用手动 Actions 的 `validation=pir`；只把独立核对通过的内部观察窗记入局部结果。

## 为什么只到表的输入和结果

- [Mistral 单元图](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/lab-cell.pdf)与[模式图](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/lab-modes.pdf)在 `E_0/E_1` 模式给出两张五输入表。顶半取 A、B、C、E0、F0，底半取 A、B、D、E1、F1，低位在前。每半先按 F 选择 16 行表或两张 8 行表，E 选第四地址位或两张 8 行表之一。按[表块定义](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/srcdoc/lab-doc.txt#L25-L27)与 [nextpnr 的地址计算](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/uarch/mistral/lab.cc#L790-L811)对照。计算的是各局部模式内的查表地址电平和选中表位的原始值。
- [nextpnr 的反相假定](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/uarch/mistral/lab.cc#L860-L888)尚有 TODO。Mistral 的[端口表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/lab-dp2r.rst)只标注路由节点反相，不能独自核实整段极性。不从 GOUT/GIN、寄存器、封装、时钟或反馈路径取值。按查表地址全反、结果全反两种故障检查读回能区分不同约定；不以此证明外部极性。普通 LAB 不得套用 MLAB 置换，沿用 [#24](https://github.com/Ravenslofty/mistral/pull/24) 中同名位不通用的风险判据。

## 窗口内的真实坐标

[裸片列、位置区间](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L13-L18)与 [CRAM 基址](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cyclonev.h#L1101-L1105)确定 LAB.016.018 的起点 (1499,1550)。相邻 015 列为 MLAB。按[展开规则](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/tools/mux_to_source.py#L83-L116)，ALM 0 的局部 (x,y) 对应 (1499+x,1635−y)，ALM 5 对应 (1499+x,1550+y)。**两者行方向相反。** 每个窗口为 30 列、每列 8 位，按 x 递增，物理 y 小者为低位；先发 0 再发 5，共 60 字节。只有[表与模式字段](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/lab-mux.txt#L56-L69)有位义：64 位 LUT_MASK、TMODE=0、BMODE=0、ARITH_SEL=6（LUT）。空白零位和未用窗口仅是容器占位，不代表器件默认配置。无 RBF、延迟和电气信息。

## 数字交付与反例

1. 两个独立 3 位值分别与同一个 2 位标签拼成地址，标签在低位。命中信号检测第一地址等于 KEY，拒绝信号检测第二地址不等于 11。KEY 取 9、25。源级仿真及每次读回各验 256 组组合；命中 8 行、拒绝 248 行。按 `tag + 4 × first + 32 × second` 排列，换 KEY 应在第 9 行首差，仅第一路变化。
2. 分别在 0、5 号落点，交换 A/B、上下半互换，各取原序与逆序。每种接线 × 两种 KEY × 种子 1、7、41 × 直接声明与只交接编制包，共 96 份，预期 16 组不同字节。原稿顶半真值 `00000200`、底半 `fffff7ff`，换 KEY 后只变顶半两位。ALM 0 原接线的两处为 (1509,1631)、(1519,1631)；ALM 5 为 (1509,1554)、(1519,1554)。两种入口还要逐项核对布局、电路和镜像。撤回后恢复原始交付。
3. 从原稿逐位翻转两半 64 个真值位与 11 个模式位，必须检出具体输出行或模式；交换两窗、截断、污染空白、错误地址相位、错误数据相位和挪用 MLAB 位置均要拒绝。沿用共用输入与出口竞争反例：把上半独占脚与下半独占脚互换、单独把一个输出移到另一 ALM、两表的 ARITH_SEL 声明反写、无有效时序要求九档选择之一，均不得发布半包。错误后重新用两种入口交付。不能把拒绝未建模路径当成全片硬件无解。
