# 旧版器件时序：哪些路径有数据，哪些还不能判断

先看[旧包的最大延迟与缺口](../experiments/fabric/timing.md)，再看本轮对实际接收脚的早晚复核。旧命令、器件包和位流保持原合同；附加资料是独立实验输入，不参与生产或九档选优。若要用原生多角选优，见[第 189 阶段的具名器件描述](stage-189.md)。

## 受测参考周期 100 ns，能复算的同域结果

[Actions 53176295648](https://github.com/DreamZora/xumi/actions/runs/53176295648) 对应 Xumi `9994ff0be10236d43b6b77e3cca93555e48a9162b4a365e072463564987abe63`。GateMate 两个设计、三个种子、两个速度角的已知同域路径，共有 180 项端点建立或保持检查（计数器 48，掩码 RAM 工程 132）。[原生时序器](../experiments/stage189/coverage/evidence/53176295648/gatemate/stage189-bound.json)和[独立穷举](../experiments/stage189/coverage/evidence/53176295648/gatemate/stage189-coverage.json)逐项相同；[OpenSTA 2.0.17](../experiments/stage189/coverage/evidence/53176295648/gatemate/stage189-sta.json) 的最大绝对差为 0.01467 ps，低于预登记 0.1 ps。下面是**已知部分**的最差裕量，三个值依次对应种子 1、7、41。

| CCGM1A1 设计 | 速度角 | 建立余量 ns | 保持余量 ns |
| --- | --- | ---: | ---: |
| 计数器 | best_spd | 85.273 / 88.338 / 89.592 | 4.106 / 4.567 / 4.279 |
| 计数器 | worst_spd | 75.692 / 79.718 / 80.967 | 7.366 / 8.035 / 7.617 |
| 掩码 RAM | best_spd | 93.044 / 91.630 / 91.716 | 3.975 / 3.676 / 3.824 |
| 掩码 RAM | worst_spd | 86.924 / 84.994 / 85.614 | 6.979 / 6.735 / 6.673 |

- 在 OpenSTA 将周期缩至 1 ns 后，90 项建立均出现负裕量，每项相对 100 ns 减少 99 ns；90 项保持不随周期变化。恢复 100 ns 后数值复现。原生时序器每次删除一条最佳角保持弧，都能保留最坏角的结果并报告缺项，恢复后与原表相同。
- **两例的整体结论都是 `incomplete`。** 计数器 4 个同域端点全部可估计；RAM 工程 11 个同域端点都有可计算的寄存器路径，其中 10 个还收到无法核实 RAM 发射时钟的分支。已知的最坏裕量不能给这些端点兜底。每个种子分别有 12、47 个输入接收脚经过 `IOES`，输出无板级窗口，触发器和 RAM 均缺完整脉宽依据。
- [iCE40 的 18 份逐脚追溯](../experiments/stage189/coverage/evidence/53176295648/ice40/stage189-coverage.json)确认了专用主钟链和两组 RAM 写脚的资料边界，不能据此提交传播时钟下的全路径余量。两家均未进行实板验证。

## 同一布局分三次核验

1. `validation=targets`、`target_scope=native` 的 [原生生产](../.github/targets/native.sh)先在隔离环境生成实际位流，交由外部程序独立解码并回放。随后从锁定资料读取实际模式、引脚和时延，沿所选开关链复算并输出 `stage189-coverage.json`。两套解包程序也可接受这项检查；后续两步只供独立核验，不要求解包环境安装 Rust 或 OpenSTA。
2. [Rust 分析器复查](../experiments/stage189/coverage/bound.rs)用实际原件核对选中的站点、驱动、开关、端点和两个角的连接一致性，再将同一接收脚的开关链合成一条等效传播段，保留原物理来源和所有分支，调用 `xumi::fabric::timing::analyze_bound`。这个视图只供分析，不编码配置。逐项比较时钟插入、所有同域建立与保持以及缺口；删去一个角的一条保持要求后，该角要报告缺项，另一角不变，再恢复原值。见 `stage189-bound.json`。
3. [OpenSTA 复查](../experiments/stage189/coverage/sta.py)使用同一组单元和接收脚的传播范围，不读取原生计算出的到达时间、时钟偏斜或关键路径作为输入。为每个真实 LUT 写出真值函数，各物理位置分别给出延迟。每个工作角读入早晚两份 Liberty，启用传播时钟，关闭共同路径悲观消除，与原生检查口径一致。只对有数据的寄存器发射路径查询建立和保持，不能让没有约束的输入或 RAM 时钟参与签收。详见 [OpenSTA 指令](https://opensta.readthedocs.io/en/latest/Commands/)、[Ubuntu 26.04 包](https://packages.ubuntu.com/resolute/opensta)和 `stage189-sta.json`。

[预登记](../experiments/stage189/coverage/README.md)固定了真实器件资料、各项反例和可接受误差。两种分析方法共用器件数据库，能检查计算和接线差错，不是两套独立硅测结果。

## GateMate：两角分别看发射与捕获

[器件资料](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)为 1.15，使用 `best_spd` 和 `worst_spd`。在各自速度角内取上升、下降共六个观测值的区间，不跨角混用。[GLBOUT 数据读取方式](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py#L454-L469)对应的最坏角参考 0 → 全局 0 原始上升三列为 2436、2435、2435 ps，下降为 2395、2394、2393 ps。直接使用最后一列会漏掉 1 ps；本轮保留逆序记录并取 2393..2436 ps。两角分别校验 CPE 上下半块、输入时钟选择、非 ECC 存储端口和模式位。转发到寄存器或存储写脚的组合逻辑，建立要求加其最迟到达，保持要求减其最早到达。

[互连核对](../experiments/stage189/coverage/links.py)按配置位位置和选择值还原 [IM、OM、交换盒和全局分配](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3653-L3785)，连同全部路径与旧表的最大值口径核对。类时延沿用公开数据库指定类型，不是逐地点实测。结构边必须由同一路径中紧邻的有效传播段计费；未找到独立延迟的 [IOES](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3793-L3799) 仍是缺口。[全局线直连 RAM 时钟](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4409-L4414)没有真实抽头延迟，按未覆盖记，不把图上同线当成硅上同时到达。没有完整的高低脉宽要求时不能推断占空比达标。

每个 `runs[].corners.<角>` 的 `cells` 对应交付电路的单元次序，`routes` 中的 `hops` 是该次路径从源到接收脚的有序开关。沿 `internal[].setup_routes`、`hold_routes` 或 `gap_routes` 可回到这些连接。相同接收脚允许同时有一条可计算路径和另一条不完整路径；数值只代表已知部分。报告的 `missing_setup`、`missing_hold` 和 `missing_steps` 必须一起查。

## GateMate：为什么有脉宽记录，仍不能签核

按[追加判据](../experiments/stage189/coverage/README.md#追加判据从原始时序列查到实际管脚)，[原始列检查](../experiments/stage189/coverage/gm_raw.py)将器件表与实际镜像分开读取。在新报告中查 `raw_timing` 和 `runs[].controls`。此前的 180 项只涉及建立和保持，不含这项检查。

| [Peppercorn 1.15 原始文件](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e/delay) | best_spd | typ_spd | worst_spd |
| --- | ---: | ---: | ---: |
| 非 ECC RAM 第 14 项 `time1`，每列 ps | 273 | 359 | 485 |
| 同一项 `time2`，每列原值 | 0 | 0 | 0 |
| 输入、输出延迟链每级 ps | 30 | 38 | 50 |

典型角只核对字段，不计入双角 STA。第 197 阶段外部对照所用 [nextpnr 默认选择](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/gatemate.cc#L79-L123)是 `worst_spd`；[DS1001 2026-12 表 4.2](https://colognechip.com/docs/ds1001-gatemate1-datasheet-latest.pdf#page=164)中 speed 对应 1.05～1.15 V 核心供电。它不指定每个 GPIO bank 的供电或板外时序窗口。

**RAM 采样沿可以确定。** 两个设计的 [N14](https://colognechip.com/docs/ds1001-gatemate1-datasheet-latest.pdf#page=183) 复用为 CLK0。掩码 RAM 使用 [20K、TDP、2,048 × 10 位](https://www.colognechip.com/docs/ug1001-gatemate1-primitives-library-latest.pdf#page=77)。按[控制字段](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/TileBitDatabase.cpp#L684-L721)，A0 选钟字节 `0x23` [选择 CLOCK1](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/pack_bram.cc#L47-L86)，[反相字段](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/delay.cc#L778-L813)为零时在上升沿采样。[写时保持模式](https://colognechip.com/docs/ds1001-gatemate1-datasheet-latest.pdf#page=43)下，只有使能、写使能和相应掩码位均有效才改该位。解码后对照被选位置、真实时钟连线和 RAM 的使能、输出寄存与 ECC 配置。

**原表并未分别给出可确认的高、低脉宽。** [原始时序记录](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/timing.py#L458-L490)中 1～8、329～332 共 12 个时钟号均指向 `(key,edge1,edge2)=(4,2,0)` 的同一项。A 口时钟到输出及五类建立保持项也都使用这 12 个时钟号。[展平转换](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py#L481-L492)只保留两组三列，丢掉了沿标签和时钟号。现有资料未说明沿编码如何对应脉宽极性，也没有时钟号到实体脚的对照。不能将 329 认作 CLOCK1，不能用已知的正沿采样补这个空白，更不能以第二组三个零免除另一侧检查。CPE 触发器仍缺高低脉宽要求。

**输入延迟链与 IOES 是两处硬件。** [UG1001 2025-03 第 17 页](https://www.colognechip.com/docs/ug1001-gatemate1-primitives-library-latest.pdf#page=17)和[第 20 页](https://www.colognechip.com/docs/ug1001-gatemate1-primitives-library-latest.pdf#page=20)规定参数加一才是级数。[独热设置](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/pack_io.cc#L258-L269)为 1 表示一级。逐脚从[镜像字段](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/TileBitDatabase.cpp#L241-L265)查延迟链，再按每个接收脚的首个开关核对 IOES 平面及 [IOSEL.IN1 或 IN2 驱动](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4218-L4223)。延迟链是否已计入缓冲器模型、IOES 是否有相邻覆盖依据都待核实，故不重复加时，也不消去缺项。另据 [nextpnr #1814](https://github.com/YosysHQ/nextpnr/pull/1814)，IOSEL 内的寄存器借用了 CPE 的近似约束；本轮引脚没有启用这些寄存器，不能靠换成寄存模式得到签核。

### 复测：同一引脚走了不同的输入支路

2027-01-01 UTC，[Actions 53184742594](https://github.com/DreamZora/xumi/actions/runs/53184742594) 用 [`c754cbb0`](https://github.com/DreamZora/xumi/tree/c754cbb01ed38a5c9b26a5ef2e2d65457e01bcf37d4cb7f70a54ca820317ba65) 的 [GateMate 原生镜像](https://github.com/DreamZora/xumi/actions/runs/53184742594/job/164696298939)复核上述三份原表和控制位。[逐脚记录](../experiments/stage189/coverage/evidence/53184742594/gatemate/stage189-coverage.json)中计数器 7 个、掩码 RAM 55 个活动脚在三次布局里均为一级延迟。三份 RAM 均选 `RAM_X2Y4_H` 的 A0，由 GLB0 直送 CLOCK1。以下按接收脚计数，扇出共享同一选择位时不重复计位。

| 设计 | 种子 | 来自 IN1 的接收脚 | 来自 IN2 的接收脚 | 不同 IOES 选择位 |
| --- | ---: | ---: | ---: | ---: |
| 计数器 | 1 | 12 | 0 | 2 |
| 计数器 | 7 | 4 | 8 | 2 |
| 计数器 | 41 | 12 | 0 | 3 |
| 掩码 RAM | 1 | 43 | 4 | 34 |
| 掩码 RAM | 7 | 43 | 4 | 34 |
| 掩码 RAM | 41 | 30 | 17 | 34 |

种子 7 的计数器中，`en` 从 `IO_NB_A0` 经平面 4 的 IN2 驱动 8 个接收脚。只反转解码后的配置位 2644171，驱动就变成 (161,69) 的 `SB_BIG.P04.Y1`。三份原表分别拒绝错沿标签和时钟号 329 错指；六份镜像的独热值和 IOES 来源反例、三份 RAM 将选钟改为 `0x33` 或置反相位的反例也都被检出，恢复后原值一致。不能因两路逻辑等价而只查 IN1。

[原生分析](../experiments/stage189/coverage/evidence/53184742594/gatemate/stage189-bound.json)和 [OpenSTA 2.0.17](../experiments/stage189/coverage/evidence/53184742594/gatemate/stage189-sta.json)再次核对同一范围的 180 项，最大绝对差 0.01467 ps。两角时序仍为 `incomplete`。本轮 [iCE40 的 18 份回放](../experiments/stage189/coverage/evidence/53184742594/ice40/stage189-coverage.json)也保留原来的负沿写与主钟缺项。

若要补齐时序，还需厂家说明 IOES 与前后段的计费边界、GLB0 到 RAM 的实际时延、各单元的脉宽要求，并由工程给出 I/O 环境及预算。[厂家 1.8 V IBIS Rev 1.0](https://colognechip.com/downloads/ibis/rio25_zg_gpio_lvds_1d80v.ibs)列出的是一对焊盘和供电，未给出 FBGA324 的逐脚封装参数；[回放模型的 I/O 缓冲](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v#L104-L116)仅传递逻辑值。两者都不能补这些时延。

## iCE40：缺失的部位不是整个时钟入口

[IceStorm 的时序边清单](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/tmedges.txt#L166)和 [Lattice iCEcube2 时钟路径示例](https://www.latticesemi.com/-/media/LatticeSemi/Documents/UserManuals/EI/iCEcube2201602UserGuide.ashx?document_id=51567#page=146)表明专用输入与布线逻辑驱动的全局缓冲不同。下面按[原始记录](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx8k.txt)分别向外舍入，单位 ps。

| 数据段 | HX1K | HX8K | UP5K |
| --- | ---: | ---: | ---: |
| IO_PAD | 540..590 | 540..590 | 540..590 |
| PRE_IO_GBUF | 1008..1409 | 1372..1863 | 1106..4371 |
| gio2CtrlBuf | 未覆盖 | 未覆盖 | 未覆盖 |
| GlobalMux | 62..155 | 62..155 | 93..279 |
| ClkMux | 186..309 | 186..309 | 329..928 |

`gio2CtrlBuf` 的两个传播记录均为 `0:0:0`。工具示例中该段也无独立增量，但无法据此确认当前料号时延已计入哪段。普通 I/O 和 `ICE_GB` 不能替代此段；使用最长跨距估计最大时延的互连类也不能反推出实际路径的最小时延。负沿写 RAM 的 41 个写脚分别缺建立与保持弧：8 根地址、16 根数据、16 根掩码和写使能。不能把输入数据的下降沿相对正写沿的记录错认成负写沿记录。

在 `stage189-coverage.json` 中，`libraries.<料号>.cells` 给出有依据的建立、保持及传播范围；`runs[].receivers` 依次为电路下标、物理站点、捕获脚、建立和保持。每个 `paths` 条目按原时序见证序号、发射单元、捕获单元、捕获脚定位，并列缺失原因。仅有一个时序表的 `min:typ:max` 不能代替多套独立工况。
