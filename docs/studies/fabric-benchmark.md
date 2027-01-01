# 比厂家更快：原生 FPGA 实现的判定方法

2027-01-01 · [后续路线](../roadmap.md#第-184-至-197-阶段) · [算法取舍](fabric-speed.md) · [九档定义](fabric-profiles.md)

**目标是更早交付同等质量的可用镜像，且综合、布局布线、镜像生成三段分别胜出。** 现有 [48 份独立回放](../stage-183.md)回答的是行为问题。[现有计时工作流](../../.github/tests/measure/README.md)测的是工程检查和仿真。两者都不能给出相对厂商的倍率。以下是执行合同，不是已有成绩。

## 先选能做公平比较的对象

| 参赛对象 | 必须实际跑的对照 | 防止错误归因 |
| --- | --- | --- |
| 安路 EG4S20NG88 | 首个新增目标。按 [TD 2026.2_SP1 的 EG4 对照方案](fabric-eg4-yadan.md#td-对照与-yadan-实板分开验收)固定可用策略、型号、时钟、引脚和生效参数，分测综合、物理实现、最终 STA 与 bitgen | 同一 YADAN 板级约束。区别 TD 产生的镜像与 Xumi 原生镜像；实板观测另计。不能把 TD 多种子最优一次或其他系列的优化等级当成基线 |
| GateMate CCGM1A1-FBGA324 | 现有开源对照先行。按 [Cologne Chip UG1002，2026-05 版第 5 页](https://www.colognechip.com/docs/ug1002-toolchain-install-latest.pdf#page=5)锁定配套 Yosys、nextpnr-himbaechel、gmpack 与原始约束，留可复建版本 | 厂家推荐的是开源组合。只在版本和调用一致时称为该版推荐流程；[仓库自行锁定的工具](../../.github/targets/README.md)另列。不能推论胜过其他专有工具 |
| iCE40 HX1K-TQ144、HX8K-CT256、UP5K-SG48 | [iCEcube2](https://www.latticesemi.com/en/Products/DesignSoftwareAndIP/FPGAandLDS/iCEcube2) 先核具体版本的料号支持，分别记综合、[放置、布线和 Bitmap Generator](https://www.latticesemi.com/-/media/LatticeSemi/Documents/UserManuals/EI/iCEcube2201602UserGuide.ashx?document_id=51567#page=101)；UP5K 另对照实际可用的 [Radiant](https://www.latticesemi.com/api/document/download?id=55427) | IceStorm 与开源组合只作独立参考。不能拿两种不同速度级对比 |
| AMD/Xilinx Artix-7 | Vivado 适用版。记录综合、优化、放置、物理优化、布线、[设计规则检查](https://docs.amd.com/r/2026.1-English/ug906-vivado-design-analysis/Synthesized-Design-and-Implemented-Design)和写位流。另测[增量检查点](https://docs.amd.com/r/2024.1-English/ug904-vivado-implementation/Incremental-Directives) | 必须启用同等时序要求，不能只测 `route_design -no_timing_driven`；[Versal 的 PDI](https://docs.amd.com/r/en-US/ug835-vivado-tcl-commands/write_device_image)另算格式和工作量 |
| Altera Cyclone V | [Quartus Prime Standard 受支持版](https://docs.altera.com/r/docs/683593/25.1std/quartus-prime-standard-and-lite-editions-version-25.1std-software-and-device-support-release-notes/timing-model-power-model-and-device-model-status?section=wgw1734014922606__fn_speedgrade)，按实机记录综合、Fitter、TimeQuest、[Assembler 与 SOF](https://docs.altera.com/r/docs/683528/18.1/quartus-prime-standard-edition-user-guide-programmer/programming-flow)，另测[分区保留](https://docs.altera.com/r/docs/683283/18.1/design-compilation-user-guide-quartus-prime-standard-edition/optimizing-a-timing-critical-partition?contentId=9YCBZedJvC~H0xThwPf3Ow) | 不能把[Pro 的各步](https://docs.altera.com/r/docs/683562/24.1/an-307-altera-fpga-design-flow-for-amd-xilinx-users/place_design/route_design)照抄到 Standard。若需原始配置流，必须把双方到同等输出的转换也计时 |
| Efinix Titanium Ti60 | [Efinity 命令行手册 v1.0，第 6 页](https://www.efinixinc.com/docs/efinity-command-line-v1.0.pdf#page=6)的 compile 全流程和可观测的 map、pnr 等分段 | 不以相邻两次命令总时间相减猜编码时间。没有可用的单段边界就标为不可比较。只做 XLR 压力题没有参赛资格 |

按厂家、可售料号、封装、速度级和模式分行，记录工具发行版、补丁、器件库、环境和完整参数。各家分别有「具备数据」「能生成」「独立回读」「同等质量」「分段胜出」五列；不能横向借证。没有可分发资料时用显式输入。由维护者提供允许此用途的安装、授权和隔离的受信任 Actions 运行器；按适用条件核对是否可公开对比。受限材料不进入仓库、普通 PR、缓存或公开附件。缺任一条件仅暂停对应行，保留为未测，不采购、不烧写。

## 哪一段算谁的时间

1. **冷启动与常驻。** 入口从提交完整输入到收到交付物；包含启动、验锁、加载器件、数据转换、同步等待、落盘和报告。另列启动、首次请求、预热后不改稿、连续新稿、重启进程、一次性制包和检查点生成开销。新进程不等于磁盘冷缓存。首次取许可证的等待单列，不把排队当作算法慢。常驻对常驻，若厂家只支持批处理，分别列用户实际路径和重启对重启。
2. **综合。** 等价的 Xumi 源与可读、参数匹配的 RTL 输入到映射网表；冻结同源导出 RTL 时不能预先替厂商做部分技术映射，另用独立手写惯用 RTL 复核。分别报告前端与逻辑/技术映射的可见边界。如果不能隔离前端，只能称「各自输入到映射网表」。共同从 Xumi 开始的用户流程另计 RTL 导出，不据此宣布纯综合胜出。
3. **布局布线。** 计入打包、外围与时钟规划、放置、布线、物理优化、重试及必需时序分析。能交换网表时用同一份约束、已映射单元和连接做严格对照；否则报告原生全流程内该段贡献和输入规模差，不能宣称同网表算法胜出。竞赛预放置或预接时钟数据只测局部算法。
4. **位流生成。** 起点为合法的布线结果，终点为等价模式下可加载文件写完。先比较同等编码义务，包括默认开关复查、整组补写、规则检查、帧校验、填充和必要格式转换。相同物理配置不能互换时，单列各自原生交付成本和实际字节；不能拿压缩流与未压缩流、局部更新与完整镜像比较。微基准即使更快也不代替这一项。
5. **端到端。** 同时给出从同等输入到首份合格镜像、到独立验证通过的总等待。并行阶段按墙钟计一次，输出时间线和未归属时间，绝不把总时间硬拆成各段。生产只运行 `xumi`；解码和参考模型另进程执行。双方共同的独立检查强度相同。

## 用哪些电路排除局部最优

- **固定开销**：单 LUT、分频灯、审计子电路；同一逻辑换大小器件，分别改真值、改脚再撤回。不以这组宣布胜出。
- **真实混合负载**：带掩码 RAM、双钟 DSP 查表、[三窗跨域互连与双探头](../stage-172-physical.md)、[分拣站完整工程](../../experiments/stage183/README.md)、[FFT](../../experiments/fft/README.md)、[带阻塞的分银行张量阵列](../../experiments/stage102/tensor/README.md)、[R8 启动到末帧](../../examples/r8/README.md)。每个器件至少选逻辑密集、存储或算术密集、跨域或高扇出三类，并有可容纳的完整多文件系统。原规格放不下按失败原因记录；另列缩小版，不能顶替。相同引脚夹具与业务逻辑分别计资源。
- **压力与独立保留**：按最紧可分配资源选 20%、60%、85% 附近和一档超容量，固定实现前的参考规模与允许范围。分别增大控制集、长线扇出、共享站点、跨区割、异构硬块邻接。以非对称输入和可观察状态防止优化删除。另封存未参与调参的实际设计和修改序列。可用 [Titan](https://docs.verilogtorouting.org/en/latest/tutorials/titan_benchmarks/) 等已映射网表检验规模，但不能计作完整 Xumi 源到位流结果。
- **编辑**：原版、只改初始化、换算术、改变扇出、换脚、收紧周期、换速度级、换档、撤回。对照全量和厂商最佳可用增量路径。首次生成检查点、放弃复用与重跑都计费，报告开始回本的改稿次数；只比较那些确实变过的输入。

## 怎样才叫快过厂家

**先过质量门槛。** 两边都以同一外部端口和逐拍预期检查，最终镜像能独立恢复关键资源与连接；同引脚和电气模式、同有效时钟与例外、同检查角，必要端点覆盖完整，建立和保持最差裕量不为负、总负裕量为零，无新增未约束路径或违规。对齐路径和检查方法；缺少可比模型时不以 Xumi 理想时钟估算对抗厂商签核。记录实际资源向量和限制池。不同厂家的 LE 或 LUT 不能直接换算。必须把厂家结果也投到同一套可核实的物理口径；资料不够时不声称质量持平。

对[九档](fabric-profiles.md)逐一比较。仅按厂家档名配对不够：在公开校准集预选厂家默认、面积、性能与满足同等检查的快速策略，固定后在保留集运行，各档比较**达成不劣于该档质量目标的最快厂家设置**。双向核对：Xumi 也须达到预先冻结的厂家质量基准及项目限制。用同一组允许资源上限、时序底线与该档代价上限构成质量区间；在区间内再报告各自实际差异。额外给出全部候选的速度、资源、裕量前沿。不能只挑最慢厂家设置；无共同区间不作胜负比较。一次调用内部探索多个方案，计入全部工作。

- 工具预先固定版本、种子策略、线程和内存上限。同机独占窗口、同频率策略、同存储，单线程与相同多核上限分开，额外加速硬件单列。两窗各轮换两份独立基线 A/R 和候选 B 的顺序。厂商安装不可复制时隔离运行目录和状态、注明共享项。可指定种子至少用 1、7、41；不支持时重复独立运行，不能说是同随机路径。
- 常规编辑每窗至少 101 对；昂贵任务每窗每项至少 7 对作筛查，正式胜负至少 21 对，分层覆盖上述种子。先核行为、合法性、质量和成功率。保留每次失败、超时、峰值内存、CPU 时间及 P50/P95。不能只按成功样本宣布全组获胜。工具无解、超时、缺资料、未授权和未测分列。
- 对每轮计算 `q = B / √(A×R)`；同版噪声 `η = exp(median(|ln(A/R)|)) − 1`。两窗分别要求配对中位节省 `1 − median(q) > max(5%, η)`、按种子和运行批次分组重采样的 95% 区间下界大于零、候选 P95 不劣于基线、无新增交付失败。同一机型不足以支撑跨平台结论。
- **最终目标逐格通过。** 分工具、器件、工程、档位、冷暖与阶段保留矩阵。某格失败就只陈述已胜的具体格，不以几何均值抵消；只有三个分段和完整流程的必测格都胜出，才可宣布对应范围整体领先。暂缺厂商工具或分段不可测，该目标保持未完成。优先用小规模筛查和消融修复短板，最终固定候选只在手动授权的测量任务中跑完整矩阵。
