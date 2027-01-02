# HX8K：一根专用主钟实际送到了哪里？

2027-01-02 UTC · 基线 `310d2fcd` · [第 195 阶段整机](stage-195-systems.md) · [原时序范围](stage-189-coverage.md#ice40缺失的部位不是整个时钟入口)

## 预登记：先核对引脚和时钟域

将[第 68 阶段 HX1K 预算](stage-68models.md#时钟限制能用在哪里)的检查方法用于 HX8K-CT256 的原生镜像，但必须按具体料号、球号与真实连接重新选取限制。手写和默认两种闸机、告警工程，每种用种子 1、7、41，另各撤回一次，共 14 次正常交付。行为首差由[原生回放](../experiments/stage195/systems/physical.py)另验。故障稿和缺时序的拒绝稿不计作成功设计。

- [Lattice FPGA-DS-02029-4.3 表 3.2](https://www.latticesemi.com/api/document/download?id=49312#page=12)和[表 4.26](https://www.latticesemi.com/api/document/download?id=49312#page=34)给出全局时钟的可达用途及 HX 的商业参考条件（85 °C、1.14 V）。全局缓冲上限 275 MHz，最小脉宽 880 ps，器件内全局时钟偏斜最大 300 ps。不能用 HX1K 的 727 ps、同一 I/O 组的数据偏斜 290 ps，或 PLL 的输出脉宽代替。此处仅把最小脉宽分别施加在名义高、低时间上，不把它当作每个触发器的脉宽要求。
- [HX8K 引脚表 3.1](https://www.latticesemi.com/view_document?document_id=49386)工作表 Pinout 的 CT256 列 G31 把 J3 列为 GBIN6；[IceStorm 的专用脚映射](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icebox/icebox.py#L2164-L2173)中，同一球位对应 (0,16,1)，选择的是内部编号 1，不是 6。按八个球位交叉核对两套编号，再由镜像还原入口、列缓冲、每个使用中[逻辑块的公共时钟、极性和四个采样脚](https://prjicestorm.readthedocs.io/en/latest/logic_tile.html#logic-block)。所有普通数据脚为未寄存模式，不适用同表 PIO 寄存器的 tCO、tSU 和 tH。
- [nextpnr #390](https://github.com/YosysHQ/nextpnr/issues/390)报告两个派生时钟之间的路径没有受同域检查约束。[上游漏沿反例](studies/pir-regressions.md)也要求按真实沿把关。本次只给两端来自同一外部球位、同一实际全局网络的上升沿 FF 路径施加一次 300 ps 不利预算。不向异步、跨域、I/O、直通或时钟插入路径推广。统一压力值也扣减自反馈，单列同一 FF 的原始余量，不能从中推断同一时钟脚本身有偏斜。
- 原始输入为 10 MHz，高低各 50,000 ps，脉宽相对限制各有 49,120 ps。275 MHz 边界允许，增加 1 Hz 须报超频；单独把高或低缩至 879 ps 必须分别报错，880 ps 时恢复。删专用入口、误用同号网络、关列缓冲、切换采样沿、改普通 I/O 模式、冒用其他时钟、删掉一个同域端点或篡改数据路径，都要在对应检查被检出，撤回后恢复。
- 每份独立遍历实际 D 输入锥，按原生互连最大延迟、IceStorm 的实际输入脚、时钟到 Q 与建立约束，重算所有同域数据路径并核对原报告中四个最晚端点。种子 1 的默认闸机在[先前交付](../experiments/stage195/compare/evidence/53212983206/ice40/compare.json)的最慢同域数据路径为 5,569 ps，按 100,000 ps 周期原余量 94,431 ps，扣偏斜后为 94,131 ps。10,000 ps 周期和 9,701 ps 的数据加建立需求应令压力值变为 −1 ps。实际交付若改变布线，应按本次路径重算并报告变化，不能替换历史值。
- `gio2CtrlBuf` 在[锁定表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx8k.txt)中只有零值，不能推断实际插入延迟。保持、传播时钟、引脚到引脚、其余工况及器件签核仍分别保留缺口；不改变原九档拒绝。不得把 300 ps 加给时钟弧、两个端点分别减一次或按各级开关重扣。

在 Actions 选 `validation=targets`、`target_scope=195`。待两项工程的原生回放成功后，在同一份 IceStorm 20250207 数据及当次结果上执行：

```bash
python3 -B -m experiments.stage189.coverage.ice_global "$DATA_ROOT" \
    "$RUNNER_TEMP/evidence/systems195" "$RUNNER_TEMP/evidence/ice-global.json"
```

## 从镜像到逐脚预算

[原生回放](../experiments/stage195/systems/physical.py)将位流交给 `iceunpack` 和 `icebox_vlog`，核过逻辑行为后保留 `recovered.asc`、`raw.v` 和原文件副本。[时钟核验](../experiments/stage189/coverage/ice_global.py)先按[厂商引脚](https://www.latticesemi.com/api/document/download?id=47778#page=7)核对专用入口，再循实际逻辑块的 `lutff_global/clk` 反查开关。IceStorm 的 `.gbufpin` 是焊球输入，`.gbufin` 是从内部导线接入，不能混用。八个 GBIN 依次对应 F7、C8、H16、H11、K9、R9、J3、G1，IceStorm 则按 7、2、5、0、3、6、1、4 编号。J3 的实际选择位是 `.extra_bit 0 871 270`。入口、列缓冲和块内时钟选择三个条件缺一不可。

- [IceStorm #273](https://github.com/YosysHQ/icestorm/issues/273)涉及 HX4K 的 PLL 专用脚，不是本次 HX8K 的错误报告。它提醒检查实际焊球的入口条件；这里将 J3 换成普通 A1，列使能不变也必须拒绝。[nextpnr 的列缓冲初始化](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/bitstream.cc#L754-L786)会同时打开多条列线，不能只查列使能。误把厂商 GBIN6 接到同号的内部网时，五位选择码会从 `00110` 变成 `11100`。负例在原布局副本上修改，真实网不是按报告中的局部 ID 猜的。
- [数据路径复算](../experiments/stage189/coverage/ice_setup.py)按捕获脚逆序遍历源寄存器、LUT 和真实扇出路径，枚举同域源。互连延迟依[原包](../experiments/fabric/ice/README.md)按实际选中的开关最大值计，原始路径只在重建后参与核对。列出每个端点的 `internal_paths`、最晚支路有序索引、`ideal_ps` 和 `budgeted_ps`。这里是名义波形和全局偏斜的保守检查，不是传播时钟下的最差硅延迟。
- 与每组数据一起查 `ice-global.json` 的 `boundary`、`rejected` 和 `runs`。四个接收端可能只用三个不同的逻辑块，因此以实际寄存器脚计数，不按物理开关数量推算。跨端口资料、未定插入延迟和未签核状态各自保留。

## 实测：四个采样脚可以只用三个时钟开关

2027-01-02 UTC，[Actions 53282127025](https://github.com/DreamZora/xumi/actions/runs/53282127025/job/165007022143) 在 [`7113d354`](../experiments/stage189/coverage/evidence/53282127025/ice40/revision) 上完成[两项整机回放](../experiments/stage189/coverage/evidence/53282127025/ice40/summary.json)。12 次正常交付和 2 次撤回恢复共复核 **56 个采样脚、133 条同域分支**。告警默认稿种子 41 的 `recorder.samples[1]`、`recorder.samples[0]` 在 X10Y31 的 dff1、dff3，确实共用时钟线 44016。按开关数统计会少算一个端点。所有交付的 J3 名义高低脉宽余量均为 49,120 ps。

[逐端点结果](../experiments/stage189/coverage/evidence/53282127025/ice40/ice-global.json)中，每组的最小同域建立余量如下，已扣除一次 300 ps 预算。单位 ps，顺序为种子 1、7、41。这里不含整机的输入、输出与直通路径。

| 工程 | 默认 | 手写 |
| --- | ---: | ---: |
| 闸机 | 94,131 / 93,163 / 93,163 | 95,157 / 94,441 / 95,143 |
| 告警 | 95,164 / 94,848 / 94,848 | 94,848 / 94,862 / 94,454 |

闸机默认稿种子 7 的最慢路径从 `box.full` 到 `ledger.earned[1]`。按[原件](../experiments/stage189/coverage/evidence/53282127025/ice40/systems195.tar.xz)中 `systems195/toll-2/7/default/chip/report.json` 的 `timing_analysis` 查：路由 19、27、39、12 合计 4,410 ps，弧 5、15、31、35、44 合计 2,127 ps，余量为 100,000 − 4,410 − 2,127 − 300 = 93,163 ps。手写种子 41 的最慢路径则为 `ledger.earned[0]` 自反馈；其原始余量为 95,443 ps。

11 个接线、模式与路径反例均按预期检出。频率超过 275 MHz 上限 1 Hz、两种 879 ps 短脉冲分别报错，收紧建立预算得到 −1 ps。整机另检出两项错误修改，首次偏差为闸机第 5 拍、告警第 2 拍；撤回后镜像与端点结果均恢复。18 次九档请求仍因缺早晚场景拒绝。每份交付的四条主钟路径仍缺完整插入延迟；保持未测，签核为 `incomplete`。本次为无板卡数字核验。
