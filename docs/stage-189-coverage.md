# 旧版器件时序：哪些路径有数据，哪些还不能判断

先看[旧包的最大延迟与缺口](../experiments/fabric/timing.md)，再看本轮对实际接收脚的早晚复核。旧命令、器件包和位流保持原合同；附加资料是独立实验输入，不参与生产或九档选优。若要用原生多角选优，见[第 189 阶段的具名器件描述](stage-189.md)。

## 同一布局分三次核验

1. `validation=targets`、`target_scope=native` 的 [原生生产](../.github/targets/native.sh)先在隔离环境生成实际位流，交由外部程序独立解码并回放。随后从锁定资料读取实际模式、引脚和时延，沿所选开关链复算并输出 `stage189-coverage.json`。两套解包程序也可接受这项检查；后续两步只供独立核验，不要求解包环境安装 Rust 或 OpenSTA。
2. [Rust 分析器复查](../experiments/stage189/coverage/bound.rs)用实际原件核对选中的站点、驱动、开关、端点和两个角的连接一致性，再将同一接收脚的开关链合成一条等效传播段，保留原物理来源和所有分支，调用 `xumi::fabric::timing::analyze_bound`。这个视图只供分析，不编码配置。逐项比较时钟插入、所有同域建立与保持以及缺口；删去一个角的一条保持要求后，该角要报告缺项，另一角不变，再恢复原值。见 `stage189-bound.json`。
3. [OpenSTA 复查](../experiments/stage189/coverage/sta.py)使用同一组单元和接收脚的传播范围，不读取原生计算出的到达时间、时钟偏斜或关键路径作为输入。为每个真实 LUT 写出真值函数，各物理位置分别给出延迟。每个工作角读入早晚两份 Liberty，启用传播时钟，关闭共同路径悲观消除，与原生检查口径一致。只对有数据的寄存器发射路径查询建立和保持，不能让没有约束的输入或 RAM 时钟参与签收。详见 [OpenSTA 指令](https://opensta.readthedocs.io/en/latest/Commands/)、[Ubuntu 26.04 包](https://packages.ubuntu.com/resolute/opensta)和 `stage189-sta.json`。

[预登记](../experiments/stage189/coverage/README.md)固定了真实器件资料、各项反例和可接受误差。两种分析方法共用器件数据库，能检查计算和接线差错，不是两套独立硅测结果。

## GateMate：两角分别看发射与捕获

[器件资料](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)为 1.15，使用 `best_spd` 和 `worst_spd`。在各自速度角内取上升、下降共六个观测值的区间，不跨角混用。[GLBOUT 数据读取方式](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py#L454-L469)对应的最坏角参考 0 → 全局 0 原始上升三列为 2436、2435、2435 ps，下降为 2395、2394、2393 ps。直接使用最后一列会漏掉 1 ps；本轮保留逆序记录并取 2393..2436 ps。两角分别校验 CPE 上下半块、输入时钟选择、非 ECC 存储端口和模式位。转发到寄存器或存储写脚的组合逻辑，建立要求加其最迟到达，保持要求减其最早到达。

[互连核对](../experiments/stage189/coverage/links.py)按配置位位置和选择值还原 [IM、OM、交换盒和全局分配](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3653-L3785)，连同全部路径与旧表的最大值口径核对。类时延沿用公开数据库指定类型，不是逐地点实测。结构边必须由同一路径中紧邻的有效传播段计费；未找到独立延迟的 [IOES](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3793-L3799) 仍是缺口。[全局线直连 RAM 时钟](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4409-L4414)没有真实抽头延迟，按未覆盖记，不把图上同线当成硅上同时到达。没有完整的高低脉宽要求时不能推断占空比达标。

每个 `runs[].corners.<角>` 的 `cells` 对应交付电路的单元次序，`routes` 中的 `hops` 是该次路径从源到接收脚的有序开关。沿 `internal[].setup_routes`、`hold_routes` 或 `gap_routes` 可回到这些连接。相同接收脚允许同时有一条可计算路径和另一条不完整路径；数值只代表已知部分。报告的 `missing_setup`、`missing_hold` 和 `missing_steps` 必须一起查。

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
