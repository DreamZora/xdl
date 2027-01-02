# EG4S20NG88：YADAN 的数字接口与器件缺口

[公开输入与复跑入口](../experiments/stage194/eg4/README.md) · [事先登记的独立预期](../experiments/stage194/eg4/oracle.md) · [第 194、197 阶段验收](roadmap.md#从算法改进到厂家对照)

**灯与串口通过主机数字验证，YADAN 实板未测。** [Actions 53167709465](https://github.com/DreamZora/xumi/actions/runs/53167709465) 的 [EG4 作业](https://github.com/DreamZora/xumi/blob/4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e/.github/workflows/ci.yml#L67-L98)在 Ubuntu 26.04 用 Rust 1.99.0 构建 [Xumi 0.1.0-alpha.1，修订 `4bfa49e7`](https://github.com/DreamZora/xumi/tree/4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e)。[本次原始报告](../experiments/stage194/evidence/actions-53167709465/yadan.json)将原生器件镜像、独立器件回读、STA 和实板均记为 `not_run`。第 194 阶段 EG4 迁移尚未完成。

## 从数字灯到物理接线

- [原样分频灯](stage-194-eg4-pins-only.md)与[七稿分组对照](stage-194-eg4-connected.md)均已由 Xumi 生成与 TD 逐字节相同的主帧。[连续改表](stage-194-eg4-edits.md)另核对实际复用。从计数器最低位可跟到[反相与进位](stage-194-eg4-helper.md)、[取数](stage-194-eg4-registers.md)、[接地与模式共用控制](stage-194-eg4-modes.md)、[普通网换路](stage-194-eg4-union.md)、[复位](stage-194-eg4-reset-paths.md)和[输出垫](stage-194-eg4-pads.md)。
- 判定能否使用时，先看[主帧还有哪些不同](stage-194-eg4-whole.md)，再查[仅用描述与匿名主帧的读回](stage-194-eg4-readback.md)、[命令与两层文件校验](stage-194-eg4-transport.md)和[传播时钟下的两角检查](stage-194-eg4-timing.md)。局部写位正确仍不足以给板卡配置。
- [串口监视器](stage-194-eg4-serial-routes.md)在接线观察图中接通 108 张网和 460 个接收脚，另验[88 个组合函数](stage-194-eg4-serial-logic.md)。推广到其他电路，需重新检查[公开位置图](stage-194-eg4-public.md)、[全域邻接](stage-194-eg4-graph.md)、[异地时钟](stage-194-eg4-clock.md)和[不同接法的物理响应](stage-194-eg4-routing.md)。[分布式存储](stage-194-eg4-dram.md)、[双路乘法](stage-194-eg4-dsp.md)、[块 RAM 初始化](stage-197-init.md)和[写极性](stage-197-tdram.md)各有独立的输入与限制。

## 从故障首差到恢复

[四个故障](../experiments/stage194/evidence/actions-53167709465/yadan.json#L10-L58)的首差均命中[预登记](https://github.com/DreamZora/xumi/blob/593f8f479e5507cc6876faafa558133865d75a8ec3a918d36caaf071b01b8e8f/experiments/stage194/eg4/oracle.md)。灯反相在复位 tick 0 已错；提前一拍在 tick 12,000,003 首错，均应灭却亮。串口每位多一拍在 tick 59,257 首错，漏报 RX 告警在 tick 109,757 首错，均应高却低。tick 从 0 计，一个时钟周期占两个 tick，停钟断言单计。

恢复原稿后，解释器[逐段检查数](../experiments/stage194/evidence/actions-53167709465/yadan.json#L250-L319)与三份预登记输入的全部 47 段相符：

| 输入 | tick 数 | 输出检查次数 | 数字结果 |
| --- | ---: | ---: | --- |
| 原版 Blink，24 MHz、2 Hz | 24,000,002 | 12,000,001 | 工作拍 5,999,999 / 6,000,000 / 12,000,000 为灭 / 亮 / 灭 |
| 板级灯 | 36,000,011 | 18,000,007 | 灯亮时停钟按键，立即熄灭；松开后重新走完一个周期 |
| 板级串口 | 265,013 | 132,508 | 发出 `00 00 01 E1 02 00`，下一起始位停钟复位后从 `00 00` 重启 |

另外，Icarus Verilog 12.0 用[独立测试台](../experiments/stage194/eg4/tb.sv)逐沿检查了两个板级顶层的 [Verilog、SystemVerilog、字级与通用门级 RTLIL](../experiments/stage194/evidence/actions-53167709465/yadan.json#L320-L337)，四路结果一致。后两路由 Yosys 0.52 读取转写。观察点是顶层数字信号，没有经过 EG4 布线或板上 I/O。

[板级检查器](../experiments/stage194/evidence/actions-53167709465/yadan.json#L173-L249)拒绝了 13 个错误声明，包括 P35 冒充晶振脚、P8 冒充用户灯、串口收发互换和供电不符。Xumi 在默认 50 MHz 与板频冲突时报 `E_TIMING_CONFLICT`，删去外置约束时列出未约束的 `clk`。将板图目录误当器件数据时，两次 `implement` 均因缺 `device.json` 报 `E_DEVICE_DATA`，没有发布产物。

## 后续核对：能否保留停钟复位和串口同步链

[冻结程序 `43051ffc`](https://github.com/DreamZora/xumi/actions/runs/53181873570/job/164687222706) 已能按[具名寄存器声明](stage-190-reset.md)映射异步断言和两级同步释放。板级原稿的分频状态转移、停高复位、串口子模块共用释放链和独立 RX 同步器均通过映射电路回放。这消除了下表 `4bfa49e7` 的综合限制。

[公开位置图](stage-194-eg4-public.md)另验 M 与 L 的互斥关系。[TD 对照](stage-197-td.md)复查了实际同步寄存器；[双口 RAM 试验](stage-197-tdram.md)发现逻辑 B 口在推断后可能落到物理 A。以上结果仍缺 EG4 逐站配置数据，不能生成经独立回读的原生镜像。

## 哪些信号可以直接比

- **分频灯。** [原版 Blink](../examples/blink/compare/Blink.xum) 保留默认 50 MHz，只在本题传 24 MHz、2 Hz。它使用高有效同步复位；[板级顶层](../experiments/stage194/eg4/yadan_blink.xum)以低有效按键异步断言、两级同步释放。[层次复位规则](clocking.md#单钟层次复位)不允许把复位极性或方式不同的子模块直接嵌入，因此两者各自与同一工作拍预期比较。23 位计数和 1 位灯状态之外，板级还有两级释放寄存器。每次释放后的第 3 沿为工作拍 1；第 6,000,000、12,000,000 拍分别亮、灭。
- **串口。** [监视器](../experiments/stage194/eg4/yadan_monitor.xum)每毫秒向两字节缓冲器连续提交序号和 RX 空闲线告警。24 MHz 下 38,400 baud 的每位 625 拍，两帧连发占 12,500 拍，余 11,500 拍空闲。以第 47,998 拍采到低电平为例，两级同步后必须赶上第 48,000 拍的告警结算；收到的第二对字节应为 `01 E1`。不解码 RX 字符。这里验证串口数据，不代表读回了 FPGA 配置。

接线按 [YADAN v1.0.1 的板卡资料](studies/fabric-eg4-yadan.md#器件包和板级约束必须分开)。按[安路 DS301 v2.7.8，印刷页 12～13](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=15)复核 [NG88 引脚表](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/封装和引脚/8fh487dsjhwre78gion3q4/EG4S20NG88_PINLIST.xlsx) 的 Number 列。例如 P35 虽也能作全局时钟输入，却不接板载 24 MHz 晶振；P8 即使能作 GPIO，也不在本次用户逻辑的可分配集合。时钟约束核对的是精确的 125/3 ns；按键、LED、串口的外部延迟未给出，L0 报告不签收 STA。

## 什么还不能从数据推出

| 核对对象 | 已知事实与继续条件 |
| --- | --- |
| 器件身份 | [Project Tang 1d8b3c90](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L18-L45)中 EG4S20NG88 为 `eagle_s20/QFN88`、`0x06014c35`，EG4A20NG88 为 `eagle_20/QFN88`、`0x0c014c35`。两者主帧均为 1,259 × 3,904 位，即 614,392 字节主帧载荷。每帧数据库为 3,892 位。帧长不能区分型号或证明其余 12 位的语义。 |
| 可生产的数据 | 固定修订的[数据库读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Database.cpp#L101-L157)依赖器件的 `tilegrid.json` 和各类型的 `bits.db`。[该源码树](https://github.com/mmicko/prjtang/tree/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4)未附这些表。还需明确来源与使用范围的逐位置资源、方向开关、时钟可达性、实际速度角延迟、配置默认值和帧地址关系。[公开结构说明](studies/fabric-eg4-yadan.md#让真实物理结构决定选择)能用来审查规则，不能据此补齐缺表。 |
| 复位和布线 | 本次修订 `4bfa49e7` 的[物理综合](https://github.com/DreamZora/xumi/blob/4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e/src/fabric/synth.rs#L112-L118)只接收上升沿同步或无复位的域。开发版已能[按声明映射异步复位与释放链](stage-190-reset.md)；仍要核对这些状态及 RX 同步器是否落在真实寄存器上，复核时钟、恢复移除和同步路径。改成普通同步复位将违反停钟反例。 |
| 原生镜像和独立反解 | `not_run`。按逻辑、换钟或硬块、跨区通路三类实际电路，从原生生成的完整字节独立恢复引脚、开关、单元方程、寄存器和控制极性，回放原预期。再验同封装换错器件、删实际使用的位映射、错数据修订、修改真值和换脚后撤回。单纯读取帧或厂商自己的镜像不能代替。 |
| 厂商比较 | 维护者已确认本机已有许可。第 197 阶段须另按[同等质量和计时口径](studies/fabric-benchmark.md)核对两端的实际时序覆盖、有效配置、可隔离的阶段和整程。这里的主机回放时间不计入厂家比较。 |
| 实板 | `not_run`。先补原生镜像与反解，确认实物修订、电气条件、P23 排针负载、操作窗口和原程序恢复方法，另获授权后方可做易失配置。按键需实际按下以建立初态；两级释放不等于机械去抖。 |

## 历史灯和串口位流中，能读回多少张表？

**12 份实际工程镜像中，1,118 张有显式声明的四输入子表逐行相符，共核对 17,888 个内容位。** 这是同一组工程在不同设置下的观测量。硬件连接与寄存器尚未从镜像恢复，不能从表内容推出整机行为。

[预登记和复跑](../experiments/stage197/tddata/boards.md) · [逐份汇总](../experiments/stage197/tddata/evidence/26ad7f2a/report.json) · 2027-01-02 UTC · TD 2026.2_SP1（6.2.3.218141） · 原 Xumi 导出 `4bfa49e7` · 原始采集 `066b90fb` · 复现 `eede0e55` · 读回 `26ad7f2a`

| 输入 | 交付 | M / L 实例 | M 逻辑表 | L 逻辑表 | L 进位初值 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 手写分频灯 | 3 | 32 / 30 | 47 | 26 | 72 |
| Xumi 导出分频灯 | 3 | 31 / 31 | 41 | 38 | 72 |
| Xumi 导出串口监视器 | 6 | 161 / 162 | 236 | 446 | 140 |
| 合计 | 12 | 224 / 223 | 324 | 510 | 284 |

- **先确认读的是同一份设计。** 默认策略取种子 1、7、41，串口另取面积、时序、运行时间的种子 1。用[原工程输入](stage-197-td.md)重现后才追加位置报告。逐份核对目标、策略、同步链、引脚、布局资源、时序、校验和全部主帧负载。新旧的 12 对负载均相同。内容判定读取的是原位流。
- **独立计算逻辑表。** 按 PNL 的逻辑方程逐行求值，或取直接声明的 16 位常量。物理坐标按[跨位置规律](stage-194-eg4-sites.md)和[十二种子表行序](stage-194-eg4-halves.md)从单表试验得出，不用本批结果反推。先验 M 第一张表，179 张中包括 9 张全零。旧中线规则让 30 张内容错误，均在分频灯中。只看串口工程会漏掉这个问题。
- **九个故障均检出。** 非法方程、少实例、重占位置、单行错、换位置、F/G 互换、进位初值错、同片两表混用及缺行。原件恢复后通过。
- **仍有 222 个字段无显式预期。** M 有 124 个、L 有 98 个，包括只声明算术选择的 25 个 M 进位实例。未声明不等于全零。这里检查的是内容，不包括进位转移函数、时钟、复位、寄存器选择或逐开关路由。没有烧写板卡。

## 只给 Xumi 镜像和数据描述，能读回同一批表吗？

**可以。** [`82d32371` 的 Actions 构建](https://github.com/DreamZora/xumi/actions/runs/53226184791)在获准的本机断网环境中，用 [`device inspect DIR --image FILE`](stage-196-inspect.md#只有镜像和器件目录如何读出真值)直接检查上述 12 份 TD 原文件。每份传输共 1,280 个块，无裁零、无省略包。没有提供原工程、网表、布局、布线报告或预期值。[原生读回](../experiments/stage197/tddata/evidence/e5bf1663/summary.json)的 1,118 张表逐项与方程或常量相同。这是同一批历史材料的第二种读取路径。

- **数据覆盖。** 本轮将十二种行序与跨址规律写入一份私有的逻辑块模板。2,450 个位置共展开 29,400 处子表，470,400 个地址互不重叠。这是描述检查的规模，不代表这些位置均已被实际工程使用。数据仍缺站点模式、逐开关接线和外围，没有形成可生产的整片包。
- **文件边界。** [对照器 `e5bf1663`](../experiments/stage197/tddata/native.py)给每个文件指定设计名、日期与用户码；这三项来自文件头，不是独立身份凭据。C1 命令的用户码按其高位在前的文本核对，两个文件校验字段则是低位先写。校验、长度、完整负载读取和逻辑行序均由 Xumi 按同一份通用规则执行。程序不按型号分支。
- **传输正确仍可能错行。** 改头校验、删命令、破坏末帧、替换同封装型号均拒绝且无查询结果。另用相邻行互换的描述读第一份导出灯例，文件仍合法，51 张表中有 19 张与独立预期不符。恢复原描述后 51 张全部匹配。读取未声明的地址不能据此断言站点被使用。复跑见[原件要求和命令](../experiments/stage197/tddata/boards.md#用通用裸镜像入口重查同一批文件)。
