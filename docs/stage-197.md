# 第 197 阶段：厂商对照先看质量与计时范围

[厂家比较合同](studies/fabric-benchmark.md) · [GateMate 预登记与复跑](../experiments/stage197/README.md) · [第 186、197 阶段判据](roadmap.md#从算法改进到厂家对照)

**先把开源参考的实际分段成本量清楚。** GateMate 的[旧回放](stage-181.md)覆盖了两份公开电路，但没有逐轮分段墙钟。新入口为第 186 阶段采集可复跑的外部参考，不能用旧回放的布线日志代算总时间，也不能据此签收第 197 阶段。

## GateMate 量到哪里

输入为 4 位计数器和 2,048 × 10 位掩码 RAM，固定原 CCF、10 MHz、单线程、种子 1、7、41。两窗各设计 7 次新进程全量交付。每次先检查 24 / 4,125 拍的独立预期、4 / 44 个同域建立端点，以及镜像回读对引脚、逻辑和初始化的实际影响。逐次记录映射和布线资源向量。硬件回放使用原布线连接，尚未从外部镜像独立恢复全部互连。

| 记录 | 起止与包含的工作 |
| --- | --- |
| `export` | Xumi 源、初始化和时序到 Verilog 与映射表 |
| `synthesis` | 原样 RTL 到 Yosys 映射 JSON 和 Verilog，含读取前端 |
| `pnr_sta` | nextpnr 读取映射结果和器件数据，执行打包、放置、布线及同域时序分析，写出报告、SDF 和配置文本。不能单独拆出最终 STA |
| `image` | gmpack 从配置文本到完整文件；不含上一步生成配置文本 |
| `source_to_image`、`source_to_checked` | 分别量到镜像写完、配置往返与四路回放核对结束。两项按实际时间线量，不把各段 P50 相加 |

这组参考使用[仓库锁定版](../.github/targets/README.md)，只用于定位成本。缺厂家版本和参数对齐、保持与外部 I/O 签核、九档共同质量区间、独立 A/R/B 配对时，汇总只给实际观测，不计算倍率。未测常驻、增量、异构整机及独立保留工程。

## 厂家矩阵

以下列出每行所需的对照。开源参考与厂家流程不合并记分。受限安装、许可证、模型与运行日志不得进入公开附件。受限工具须由维护者提供获准使用的安装与受信任运行器，并核准对比数据的使用范围。

| 目标 | 对照和缺项 |
| --- | --- |
| 安路 EG4S20NG88 | [TD 2026.2_SP1 与 YADAN](studies/fabric-eg4-yadan.md#td-对照与-yadan-实板分开验收)单独验收。按实际生效参数、最终 STA 和 bitgen 留证；实板另计 |
| GateMate CCGM1A1-FBGA324 | 须核对 UG1002 推荐的整套版本与调用；下游还须独立恢复连接、补齐签核条件 |
| iCE40 HX1K-TQ144 | iCEcube2 对应料号与速度级未测 |
| iCE40 HX8K-CT256 | iCEcube2 对应料号与速度级未测 |
| iCE40 UP5K-SG48 | iCEcube2 与可用的 Radiant 分行核实和计时，均未测 |
| AMD/Xilinx Artix-7 | Vivado 同档 DRC、写位流和增量检查点未测 |
| Altera Cyclone V | Quartus Prime Standard 的 Fitter、TimeQuest、Assembler、SOF 和分区保留未测 |
| Efinix Titanium Ti60 | Efinity 全流程与可独立观测的分段未测，不能从总时间相减推断编码 |

判胜仍按[原始门槛](studies/fabric-benchmark.md#怎样才叫快过厂家)逐厂家、料号、工程、档位、冷暖和分段判断。没有同质量、同机两窗完整配对及无新增失败的证据，就不能判快过厂家。
