# 第 197 阶段：厂商对照先看质量与计时范围

[厂家比较合同](studies/fabric-benchmark.md) · [GateMate 预登记与复跑](../experiments/stage197/README.md) · [第 186、197 阶段判据](roadmap.md#从算法改进到厂家对照)

**两组厂家对照已有实测，均未达到同等质量下的判胜条件。** [安路 TD](stage-197-td.md)已取得 EG4 实际镜像；[GateMate 推荐套件](stage-197-quality.md)与 Xumi 的计数器及掩码 RAM 已从输出字节独立恢复行为。两者不与下方 28 次开发工具参考混算。

- **安路。** TD 2026.2_SP1 在断网环境完成手写灯、导出灯、串口各 12 份。默认设置下导出灯与串口交付中位数为 2.985、3.181 秒。[36 份文件](stage-197-frames.md)的 45,324 个主帧逐一核过传输边界及校验。仍缺逐位物理含义和同料号原生交付。[双口存储对照](stage-197-tdram.md)另记录了推断时的 A/B 交换。
- **GateMate。** [98 轮对照](stage-197-quality.md#表内寄存包与原包同轮复测)包含独立解包的两份推荐套件、原生包和计数器的[树形加表内寄存试用包](stage-197-trees.md)。三种子实占 14 槽，对照套件为 14、15、15。试用包相对原包多等约 172～198 ms、峰值多约 69 MiB；仍缺保持、时钟偏斜和完整 I/O 条件。

[后续 RAM 对照](stage-197-init.md)仅对来自一个位置的独立初始化报文确认字节一致；[原生 LUT4 八次改稿](stage-197-tddata.md)复现固定位置的全部负载位差。[全图](stage-194-eg4-graph.md)仍缺开关位址。[优化装载后](stage-197-load.md)，GateMate 试用包相对原包仍要多等 149 / 159 ms；两组是新实验，不能将跨主机的差额算成优化收益。

## 开源参考的两窗实际等待

第 186 阶段的 28 次参考全部交付并通过回放。按每轮布局布线及同域时序分析墙钟除以源码到镜像的实际等待，再取各窗中位数，计数器两窗均为 94.8%，掩码 RAM 两窗均为 85.7%。

2027-01-01 UTC，[Actions 53167328097](https://github.com/DreamZora/xumi/actions/runs/53167328097) 的 `reference` 任务使用 Xumi 0.1.0-alpha.1 release，受测提交 [`952f18ee`](https://github.com/DreamZora/xumi/tree/952f18eea72ef5b24f2760a6d9853f137ddf7687ef2e20d108c3ea94e8a532cb)。[工具和主机](../experiments/stage197/evidence/53167328097/environment.json)：Yosys 与 ABC 0.52-2、nextpnr-himbaechel `4f840b1d`、Peppercorn `c9fbd13c`、Icarus 12.0-3；同一台 AMD EPYC 9V74 主机，依次绑定逻辑核 0、3。每窗每设计 7 次新进程串行交付，轮换设计顺序，不清磁盘缓存。

[分段墙钟](../experiments/stage197/evidence/53167328097/summary.json)，单位 ms。前四段为 P50，末两列为 P50 / P95；7 次的最近秩 P95 即最大值。

| 设计 | 窗 | RTL 导出 | 综合 | 布局布线含时序 | 打包 | 源码到镜像 | 源码到核对结束 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 计数器 | 1 | 2.29 | 161.9 | 3,230.4 | 11.78 | 3,406.5 / 3,522.8 | 4,580.4 / 4,701.9 |
| 计数器 | 2 | 2.23 | 161.4 | 3,181.4 | 11.68 | 3,356.7 / 3,446.6 | 4,482.4 / 4,678.8 |
| 掩码 RAM | 1 | 3.08 | 1,322.3 | 8,358.0 | 82.48 | 9,752.9 / 10,268.5 | 11,976.6 / 12,386.1 |
| 掩码 RAM | 2 | 3.19 | 1,323.3 | 8,435.1 | 77.47 | 9,839.2 / 10,368.7 | 12,111.6 / 12,482.6 |

计数器与掩码 RAM 的单命令峰值分别为 994,192 和 999,340 KiB，均出现在 nextpnr。[一次性准备](../experiments/stage197/evidence/53167328097/preparation.json)中，编译配置回放助手耗时 9.880 s，生成扩展锁和核对六份执行计划耗时 46.6 ms，两项均未计入上表。

## GateMate 量到哪里

沿用[原始两份设计](stage-181.md)和各自 CCF，固定 CCGM1A1-FBGA324、10 MHz、单线程、种子 1、7、41。[逐轮记录](../experiments/stage197/evidence/53167328097/samples.jsonl)覆盖全部命令、时间线、资源向量和回放结果。每轮镜像均能逐字节复打包，同设计同种子的镜像跨窗一致。交付后分别回放原始 RTL、映射、布线和解码配置，互连仍使用原布线图。

- 4 位计数器每个视图核对 24 拍，7 个引脚、4 个同域建立端点，关键路径 3.568～4.781 ns。
- 2,048 × 10 位掩码 RAM 每个视图核对 4,125 拍，55 个引脚、44 个同域建立端点，关键路径 4.827～5.020 ns。每次映射到一块 `CC_BRAM_20K`，恢复 20,480 个初始化位。Yosys [提示三组端口从 10 位调整到 20 位](../experiments/stage197/evidence/53167328097/1-1-masked_bank/synthesis.stderr)；[映射模型检查](../experiments/stage181/masked_bank_tb.v)在实际写沿核对掩码、数据和存储内容，13 次有效写、30 个写入位均符合预期。

[故障记录](../experiments/stage197/evidence/53167328097/rejected.json)中的十份坏记录分别被拒绝，覆盖调试构建、只留最快种子、漏时序、禁用时序驱动、零时长、截短总等待、端点减少、频率不达标、回放失败和超时。另从第一窗首份 RAM 时序报告中删去 `$auto$ff.cc:266:slice$6542` 的 DIN，上升沿检查定位到该端点；恢复后重新核齐 44 个端点。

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
| 安路 EG4S20NG88 | [TD 的参数、最终 STA 与 bitgen](stage-197-td.md)已核。缺原生完整器件与独立解码。[YADAN 实板](studies/fabric-eg4-yadan.md#td-对照与-yadan-实板分开验收)另计 |
| GateMate CCGM1A1-FBGA324 | [UG1002 流程](stage-197-quality.md)及独立恢复已核；仍缺时序对齐、九档标定、常驻与增量、正式配对样本 |
| iCE40 HX1K-TQ144 | iCEcube2 对应料号与速度级未测 |
| iCE40 HX8K-CT256 | iCEcube2 对应料号与速度级未测 |
| iCE40 UP5K-SG48 | iCEcube2 与可用的 Radiant 分行核实和计时，均未测 |
| AMD/Xilinx Artix-7 | Vivado 同档 DRC、写位流和增量检查点未测 |
| Altera Cyclone V | Quartus Prime Standard 的 Fitter、TimeQuest、Assembler、SOF 和分区保留未测 |
| Efinix Titanium Ti60 | [F225 分频与复位对照输入](stage-194-ti60.md)已验。按维护者决定[跳过 Efinity 厂商对照](stage-197-efinity.md)，保留工程和普通验证步骤，不计判胜 |

判胜仍按[原始门槛](studies/fabric-benchmark.md#怎样才叫快过厂家)逐厂家、料号、工程、档位、冷暖和分段判断。没有同质量、同机两窗完整配对及无新增失败的证据，就不能判快过厂家。
