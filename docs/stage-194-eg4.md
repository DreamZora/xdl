# EG4S20NG88：YADAN 的数字接口与器件缺口

[公开输入与复跑入口](../experiments/stage194/eg4/README.md) · [事先登记的独立预期](../experiments/stage194/eg4/oracle.md) · [第 194、197 阶段验收](roadmap.md#从算法改进到厂家对照)

**两项数字输入可以脱离 TD 使用。** 它们用于在布局布线前查出频率、极性、复位、错脚和串口时序差异。第 194 阶段的 EG4 迁移仍缺可用的器件数据和独立回读。两项数字题也不能替代换钟或硬块、跨区通路与整机测试。

## 哪些信号可以直接比

- **分频灯。** [原版 Blink](../examples/blink/compare/Blink.xum) 保留默认 50 MHz，只在本题传 24 MHz、2 Hz。它使用高有效同步复位；[板级顶层](../experiments/stage194/eg4/yadan_blink.xum)以低有效按键异步断言、两级同步释放。[层次复位规则](clocking.md#单钟层次复位)不允许把复位极性或方式不同的子模块直接嵌入，因此两者各自与同一工作拍预期比较。23 位计数和 1 位灯状态之外，板级还有两级释放寄存器。每次释放后的第 3 沿为工作拍 1；第 6,000,000、12,000,000 拍分别亮、灭。
- **串口。** [监视器](../experiments/stage194/eg4/yadan_monitor.xum)每毫秒向两字节缓冲器连续提交序号和 RX 空闲线告警。24 MHz 下 38,400 baud 的每位 625 拍，两帧连发占 12,500 拍，余 11,500 拍空闲。以第 47,998 拍采到低电平为例，两级同步后必须赶上第 48,000 拍的告警结算；收到的第二对字节应为 `01 E1`。不解码 RX 字符。这里验证串口数据，不代表读回了 FPGA 配置。

接线按 [YADAN v1.0.1 的板卡资料](studies/fabric-eg4-yadan.md#器件包和板级约束必须分开)。按[安路 DS301 v2.7.8，印刷页 12～13](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=15)复核 [NG88 引脚表](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/封装和引脚/8fh487dsjhwre78gion3q4/EG4S20NG88_PINLIST.xlsx) 的 Number 列。例如 P35 虽也能作全局时钟输入，却不接板载 24 MHz 晶振；P8 即使能作 GPIO，也不在本次用户逻辑的可分配集合。时钟约束核对的是精确的 125/3 ns；按键、LED、串口的外部延迟未给出，L0 报告不签收 STA。

## 什么还不能从数据推出

| 核对对象 | 已知事实与继续条件 |
| --- | --- |
| 器件身份 | [Project Tang 1d8b3c90](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L18-L45)中 EG4S20NG88 为 `eagle_s20/QFN88`、`0x06014c35`，EG4A20NG88 为 `eagle_20/QFN88`、`0x0c014c35`。两者主帧均为 1,259 × 3,904 位，即 614,392 字节主帧载荷。每帧数据库为 3,892 位。帧长不能区分型号或证明其余 12 位的语义。 |
| 可生产的数据 | 固定修订的[数据库读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Database.cpp#L101-L157)依赖器件的 `tilegrid.json` 和各类型的 `bits.db`。[该源码树](https://github.com/mmicko/prjtang/tree/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4)未附这些表。还需明确来源与使用范围的逐位置资源、方向开关、时钟可达性、实际速度角延迟、配置默认值和帧地址关系。[公开结构说明](studies/fabric-eg4-yadan.md#让真实物理结构决定选择)能用来审查规则，不能据此补齐缺表。 |
| 复位和布线 | 基线 `f2976c1e` 的[物理综合](../src/fabric/synth.rs)只接收上升沿同步或无复位的域。即使取得器件数据，也要保证异步断言、释放链及 RX 同步器从描述映射到真实寄存器，复核时钟、恢复移除和同步路径。改成普通同步复位将违反停钟反例。 |
| 原生镜像和独立反解 | `not_run`。需从原生生成的完整字节独立恢复引脚、开关、单元方程、寄存器和控制极性，回放原预期。再验同封装换错器件、删实际使用的位映射、错数据修订、修改真值和换脚后撤回。单纯读取帧或厂商自己的镜像不能代替。 |
| 厂商比较 | 维护者已确认本机已有许可。第 197 阶段须另按[同等质量和计时口径](studies/fabric-benchmark.md)核对两端的实际时序覆盖、有效配置、可隔离的阶段和整程。这里的主机回放时间不计入厂家比较。 |
| 实板 | `not_run`。先补原生镜像与反解，确认实物修订、电气条件、P23 排针负载、操作窗口和原程序恢复方法，另获授权后方可做易失配置。按键需实际按下以建立初态；两级释放不等于机械去抖。 |
