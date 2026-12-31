# 开源 EDA 如何判断时序是否真的通过

**先问哪些路径实际参加了分析，再看它们的裕量。** 一条慢路径从报告里消失，可能是逻辑优化、时钟丢失、引脚改名或新增例外。[仓库中的 OpenSTA 2.0.17 实验](../../experiments/sta_probe/README.md)展示了同一张网表的最差裕量如何因误加例外从 −1 ns 变成 +1 ns，且无告警。

2026-12-23 查阅 OpenROAD 组织下的 OpenSTA `ff625de5`、OpenROAD `07f88e8e` 示例流程、nextpnr `08f929de` 的源码和 VPR 版本化手册。以下是上游证据与 Xumi 设计建议，未在本地联合运行这些修订。各版本命令需单独核对，例如 [OpenSTA 变更记录](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/ChangeLog.md#L45-L66)已记载 `read_liberty` 的 `-min/-max` 改用 `define_scene` 表达。

## 一条路径需要哪些证据

[OpenSTA 入门示例](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/Examples.md#L3-L21)先读取 Liberty 单元时序模型，将结构化 Verilog 网表与库关联，再施加 SDC 约束。没有互连寄生信息时，示例只用库引脚电容计算负载。可读 SPEF 提供寄生电阻电容，也可用 SDF 回标外部已计算的延时。Xumi 当前的[通用门网表](../gates.md)还需要映射到具体单元，不能由门数推出工作频率。

[OpenROAD 流程中的三个估计阶段](https://github.com/The-OpenROAD-Project/OpenROAD/blob/07f88e8e60cfedb300bd8cfe5c9889ec8181e9d0/test/flow.tcl#L76-L84)分别基于布局、[时钟树综合后的布局与传播时钟](https://github.com/The-OpenROAD-Project/OpenROAD/blob/07f88e8e60cfedb300bd8cfe5c9889ec8181e9d0/test/flow.tcl#L125-L132)、[全局布线](https://github.com/The-OpenROAD-Project/OpenROAD/blob/07f88e8e60cfedb300bd8cfe5c9889ec8181e9d0/test/flow.tcl#L169-L179)。到了[最终报告](https://github.com/The-OpenROAD-Project/OpenROAD/blob/07f88e8e60cfedb300bd8cfe5c9889ec8181e9d0/test/flow.tcl#L258-L283)，有提取规则时会提取寄生、写出并读回 SPEF，否则仍使用全局布线估计。Xumi 应记录实际走过的分支、时钟是理想还是传播、模型版本及[未回标或部分回标的网络](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/parasitics/Parasitics.tcl#L128-L147)。最终报告也可能使用估计值。

[搜索算法](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/StaApi.md#L352-L376)先求时钟到达时间，再向前传播数据到达时间、向后传播要求时间，按时钟边沿和例外分别处理。[时钟约束路径的实现](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/PathEnd.cc#L782-L791)给出两种相反的减法。下表为手算示例，假定数据到达时间和要求时间相对同一原点，已计入时钟与库约束。

| 检查 | 到达时间 | 要求时间 | 裕量 |
| --- | ---: | ---: | ---: |
| 建立，最晚到达 | 4.80 ns | 5.00 ns | 要求 − 到达 = +0.20 ns |
| 保持，最早到达 | 0.06 ns | 0.10 ns | 到达 − 要求 = −0.04 ns |

这条路径建立满足、保持违例。建议同时显示两项，并按电路列出[恢复与移除、门控使能、最小脉宽等检查](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/Search.tcl#L425-L457)是否有适用的库弧、是否执行。缺少模型时保留“未知”。

## 为什么一张绿色报表还不够

- **路径抽样与端点清单。** [OpenROAD 流程用户报告 59 个未约束端点](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts/discussions/1202)，尝试在路径报告加 `-unconstrained` 仍只见满足约束的路径。采纳的答复是用 `check_setup -unconstrained_endpoints -verbose` 取具体对象。[源码](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/Search.tcl#L33-L94)显示 `check_setup -verbose` 不指定检查项时还会检查缺时钟、缺 I/O 延时、组合环等，以警告报告并返回布尔值。[路径报告](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/Search.tcl#L366-L405)默认每组一条，并省略未约束组。两种报告都要保留，另以设计预期清单核对被切除、漏掉和多匹配的路径。
- **时钟接通与有效沿到达。** [OpenROAD #11751](https://github.com/The-OpenROAD-Project/OpenROAD/issues/11751) 报告 OpenSTA `80fbbb29` 在特定 ASAP7 门控时钟单元和常量使能下丢失上升沿，后级触发器未计时。问题由[更新依赖的合并请求](https://github.com/The-OpenROAD-Project/OpenROAD/pull/11791)关闭。所查较新源码会核对[时钟到达沿与发射弧](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/CheckTiming.cc#L353-L391)。Xumi 的原语时钟引脚应能追踪到具体跃迁与条件弧。
- **约束模式与分析场景。** [多模式多角示例](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/Examples.md#L71-L149)把功能、扫描等模式分别配上工艺、电压、温度及互连条件。场景是选定的模式与分析角组合。此修订的 [`check_setup` 入口](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/Search.i#L857-L871)取当前模式，[I/O 检查](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/CheckTiming.cc#L109-L158)还会查询模式下的角级延时。建议逐模式查缺项，逐场景对照预期的库、引脚、最小及最大延时与路径集合。只在慢角有 RAM 库时，快角应指明缺失的宏实例与模型。[OpenROAD #12318](https://github.com/The-OpenROAD-Project/OpenROAD/issues/12318) 的报告者曾在基于 `cc27ee91e0` 的构建中遇到类似缺库，载入顺序影响报错方式。该案例不代表其他版本的行为。

### 给人和 AI 看同一条结果

[nextpnr 用户 #551](https://github.com/YosysHQ/nextpnr/issues/551) 展示了重复的长信号名、难找的逻辑块和看不出耗时大头的路径报告。建议默认首行显示场景、阶段、检查类型、裕量、源和目的实例与边沿，下一行指出最大的逻辑延迟与布线延迟，分别链接 Xumi 位置、约束位置和原始引脚。没有细分数据时标明不可用。机器输出使用同一份结构化记录，保留命中对象、例外理由、工具版本和原报告。

接入 OpenSTA 时，报告名称和单位都可能引起误读。

1. [`report_wns`](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/Search.tcl#L644-L725) 将正裕量截为零。展示剩余裕量应取 `report_worst_slack`。总负裕量另取 `report_tns`，分别请求 `-min` 和 `-max`，不可拿抽样路径相加代替。
2. [命令单位](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/Examples.md#L18-L21)默认来自首个 Liberty，[内部时间](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/StaApi.md#L72-L88)用秒。[JSON 路径输出](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/search/ReportPath.cc#L1155-L1228)直接写内部时间浮点值，没有为每条路径标注场景名。建议按场景分别请求报告，外层记录场景与单位，用已知 1 ns 的裕量校准文本和 JSON。缺失的裕量字段不能填零。

## 同一份 SDC 在不同工具上会发生什么

| 入口 | 查到的行为 | Xumi 应如何处理 |
| --- | --- | --- |
| [VPR 的 SDC 手册，v9.0.0 路径](https://docs.verilogtorouting.org/en/v9.0.0/vpr/sdc_commands/) | 文档说明波形可写下降沿，但分析不使用下降沿。假路径只支持整对时钟域，能指定方向 | 对[双相样例](../../examples/clocks/phases.xum)要求目标证明能分析下降沿。禁止将单个同步器首级的例外扩大到整域 |
| [nextpnr 的 SDC 解析入口](https://github.com/YosysHQ/nextpnr/blob/08f929de7e5d41a6cf15a51280152d2934596e64/common/kernel/sdc.cc#L216-L236) | [创建时钟](https://github.com/YosysHQ/nextpnr/blob/08f929de7e5d41a6cf15a51280152d2934596e64/common/kernel/sdc.cc#L332-L370)跳过 `-name` 参数，按网络名应用频率。由参数循环可推得，遇到对象就按当时的周期建钟，若对象在 `-period 20` 前出现会用初值 10 ns。应先生成周期，再给对象并回查实际频率。[假路径处理](https://github.com/YosysHQ/nextpnr/blob/08f929de7e5d41a6cf15a51280152d2934596e64/common/kernel/sdc.cc#L420-L429)接受两个端点后仅告警，未应用例外 | 保留目标版本和选项级能力表。请求此例外时指出无法落实的源、目的和范围，阻止该目标给出完整通过结论 |

[同一 PLL 的 50/100 MHz 设计](https://github.com/YosysHQ/nextpnr/issues/390)关心跨频路径是否经过检查，[异步 FIFO 设计者](https://github.com/YosysHQ/nextpnr/issues/967)希望排除特定同步路径。建议对每个有向时钟对列出关系来源、实际分析路径和例外覆盖，不凭时钟名称或频率比判定异步。即使排除常规建立与保持检查，跨域协议、同步链后级和适用的物理延时限制仍需分别验收。

## 怎样验证增量分析没有漏算

[OpenSTA 增量算法](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/doc/StaApi.md#L378-L398)允许按门延迟变化设置传播容差，[默认值为零](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/include/sta/GraphDelayCalc.hh#L348)。[实现](https://github.com/The-OpenROAD-Project/OpenSTA/blob/ff625de5abdf33e1e771495e7a44aadcb1c8ba68/dcalc/GraphDelayCalc.cc#L1345-L1354)会更新当前弧的延迟，是否继续标记变化取决于旧值与相对变化量。提高容差可能减少下游重算，需单列为近似实验。该机制作用于时序图，Xumi 前端命中模块缓存并不能证明时序可复用。

建议在固定工具、物理输入和数值精度下做三组故障注入，比较热更新与全新进程的覆盖、例外、端点和裕量。

| 修改 | 必须观察到的变化 |
| --- | --- |
| [Pair](../../examples/hierarchy/Pair.xum) 只删除 `b` 的输出延时 | 电路结构仍可复用。报告列出漏约束的输出位及源码，`a` 的正裕量不能掩盖缺项 |
| [TwoPhases](../../examples/clocks/phases.xum) 周期不变，只移动下降沿 | 检查 `second` 的捕获沿时刻及关联 I/O 要求。目标缺乏对应能力时标为不支持，不能凭相同频率复用 |
| 映射后改变一个缓冲器的驱动强度，再删除一条本应有的 SPEF 网络 | 检查前级负载、下游到达时间和上游要求时间。缺寄生时列出具体网络、场景与回退模型，原提取结果失效 |
