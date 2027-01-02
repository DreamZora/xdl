# 新器件的公开输入：先查能否把每一位追到实际硬件

2027-01-01 · [迁移合同](roadmap.md#从算法改进到厂家对照) · [公开判据](../experiments/stage194/targets/plan.md) · [Actions 复跑](../experiments/stage194/targets/README.md)

**三个目标均未完成迁移。** 按原顺序在 [EG4S20NG88](studies/fabric-eg4-yadan.md) 之后，先用 Artix-7 检查“共用网格但可售资源不同”，再用 Cyclone V 检查“同一个时钟字段换修订后落到不同位”。Titanium 已可确定真实料号和部分约束，仍缺可用于生产与独立读回的逐项配置资料。

[Actions 53167709465](https://github.com/DreamZora/xumi/actions/runs/53167709465) 用 [Xumi 仓库修订 `4bfa49e7`](https://github.com/DreamZora/xumi/tree/4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e) 的[公开输入检查](https://github.com/DreamZora/xumi/blob/4bfa49e7faaea1857c523a912c7eda316569f1c60b09ae7fb6b8f4a50299ca6e/.github/workflows/ci.yml#L50-L65)，Python 3.14.4。三个样本与预登记一致，包括以下拒绝与缺口。[原始报告](../experiments/stage194/evidence/actions-53167709465/targets.json)中的 `native_port` 和 `image_replay` 均为 `not_run`。

| 报告分项 | 实测及反例 | 恢复条件 |
| --- | --- | --- |
| [xc7a35tcpg236-1](../experiments/stage194/evidence/actions-53167709465/targets.json#L6-L105) | 共享网格数到 8,150 个 slice；错 IDCODE、缺 INIT[63]、别名落到字 −1 均被拒绝。原表 64 位完整，末项为帧 0x00400122、字 51、位 0 | 分开核对型号总配额、封装与位置约束；RC0/1 须逐位置确认导通条件，再补所选角的传输模型 |
| [5CSEBA6U23I7](../experiments/stage194/evidence/actions-53167709465/targets.json#L107-L235) | 672 球；拒绝 se50b、两份旧时钟表和删掉的槽 1。新表中区域时钟码 2 恢复为 RCLK.000.018.0018 | 从有使用权限的 I7 封装模型补 V11 延迟，另用独立时钟边沿和 DSP 跨行端口样本核实位义，不能移用 U19 的 V11 |
| [Ti60F225C4](../experiments/stage194/evidence/actions-53167709465/targets.json#L237-L265) | 拒绝 C3 冒充 C4；删 CK# 报缺 A7，原板表恢复 B7/A7，C4 模型仍缺 | 从器件资料提供方取得可用于独立核验的 C4 站点、条件开关与 CRAM 表，再以真值和穿越路由分别改动同一 XLR，验证共存与冲突 |

## Artix-7 xc7a35tcpg236-1

[当前入口：一份器件包交付三个设计](stage-194-xc7-bank.md#一份器件包交替生成逻辑跨区和存储)。覆盖整段地址序列，功能模型只覆盖下列片内窗口。

**5,200 是容量折算值，不能据此删除 2,950 个位置。** [X-Ray 料号表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/mapping/parts.yaml)指定 CPG236、速度级 −1，[网格映射](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/mapping/devices.yaml)把 35T 和 50T 指向同一份 `xc7a50t`。原报告的 `grid_slices` 只数网格声明。此前从总量差异推断必须寻找固定禁用位置表，依据不足。

按 [AMD UG474 表 1 注 2](https://docs.amd.com/r/en-US/ug474_7Series_CLB/7-Series-FPGA-CLB-Resources?contentId=tirdSQuWvngmLJiyt9ARvw)，35T 的 slice 数由可用 LUT 和触发器数折算。[AMD 的器件视图答复](https://adaptivesupport.amd.com/s/question/0D52E00006hpJtNSAU/device-view-is-not-showing-proper-for-different-parts-of-artix-7-family?language=en_US)也区分了逻辑总量限制和布局布线位置。按 [DS180 表 4](https://docs.amd.com/api/khub/documents/2LByHkO~nSZXcei2D55fTg/content#page=3)，35T 支持 90 个 DSP 和 50 个 36 Kb RAM 块。不能把共享网格中的 120、75 直接用作上限。

| 检查层次 | 35T 应按什么判断 |
| --- | --- |
| 物理位置 | 在共享网格中按真实类型、引脚、互斥资源和专线找候选。逐项查目标封装与位置限制；不按坐标顺序截取前 5,200 个位置 |
| 逻辑配额 | 20,800 个六输入 LUT、41,600 个触发器；分布式 RAM 上限 400 Kb、移位寄存器上限 200 Kb，不能重复占用同一物理 LUT |
| [第二版观察窗](../experiments/stage194/targets/xc7-quota-plan.md) | 只投影 O6：八个位置各有独立的互斥资源，每次放置还申请一份 `xc7a35t_lut6`。实际容量仍由八个位置和连通关系约束。FF、DSP、存储等数值仅供对照，不在子图中提供 |

- **配置。** [35T 列表与引脚](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1)给出 IDCODE 56807571、分区列长和引出的站点。[ALUT 位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L13-L76)中 `INIT[8]`、`INIT[9]` 的帧顺序为 35、34，不能顺序复制。对 `CLBLL_L_X2Y25`，101 字帧中必须从字 51 开始。反例仅删第 63 项，仍要在制包前拒绝；单站别名减出负字索引也须先报错，不能写到别处。
- **连接和时序。** [LIOI3 的四条有向边](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_LIOI3.json#L1-L182)的正向 delay 均为 null。[固定边表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_lioi3.db)仅列 RC2/3，RC0/1 也不见于[配置表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_lioi3.db)。[补齐提议](https://github.com/f4pga/prjxray-db/pull/16)不能作锁定版已经具备的证据。先查传输开关的模型和适用条件，不能把空延迟直接填为 0。
- **仍需补齐。** 核实 35T 在具体封装下的可达性、用到的全部直连、−1 角和时钟/进位/IO 的模式与控制关系。以 [bitread → bit2fasm](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/bit2fasm.py)作外部读回候选，另核对列边界、行填充、ECC、组级 I/O 补写、默认导通和实际逐拍行为。仅得到一份 FASM 不能证明恢复成功；不得用 ROI harness 提供外围。

### 为什么不能把 RC0 和 RC1 一律补成常通

在 [X-Ray 线对表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L400767-L400783)中，`LIOI3_X0Y127` 的 RC0、RC1 分别与 `LIOI3_X0Y125` 的 RC2、RC3 共用导体。若同时按两边的 BYP 输入常通来建图，每根导体会接到来自两个不同终端位置的上游。反过来，[区域钟入口旁](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L366368-L366375)的 `LIOI3_X0Y125` 的 RC0、RC1 则分别连接 `HCLK_IOI3_X1Y130` 的 IMUX0、IMUX1。

这解释了为什么要查整个导体的入边，而不能只看一个瓦片的命名。[上游生成器](https://github.com/f4pga/prjxray/blob/446feafbd162bf0de1b545fa64e8555d0d5c10e3/fuzzers/071-ppips/generate.tcl#L104-L119)检查目的节点是否仅有一个上游，并以同类瓦片的一个样本生成类型表。局部共线关系不能决定钟入口的真实导通条件；[下游选择器的位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_hclk_ioi3.db)也不能代替上游证据。因此保留缺项，不向原生子图添加这两条边。

### 两个实际瓦片可直接交给制包入口

[局部描述](../experiments/stage194/targets/xc7-window/device.toml)取 CLBLL_L_X2Y25 和右邻 INT_L_X2Y25。两个 slice 各取 A…D 的 O6；[原表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_clbll_l.db)中的固定连接和[线对](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L101306)把输出接到相邻 INT，再由[可编程选择](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db)送回输入。例如 X0 的 A 经 LOGIC_OUTS_L12、IMUX_L0 到 X1 的 A3，中间选择须清观察窗的位 193。若把 LUT 直通提示也视为固定边，会凭空增加一条路径。

[Actions 53170740429](https://github.com/DreamZora/xumi/actions/runs/53170740429) 在 [`78e594f1`](https://github.com/DreamZora/xumi/blob/78e594f105837a91ac458e6222c825e89c83bf636df7b00cb804d03f6b3dc937/.github/workflows/ci.yml#L136-L143) 直接检查、编制并重新检查此描述。对照[七张上游表](../experiments/stage194/evidence/actions-53170740429/xc7-window.json)，编制后的 512 个真值位、56 条固定边和 48 条可编程边符合[追加预期](../experiments/stage194/targets/xc7-plan.md)。独立检查器分别定位到第 8 行被换到 911（应为 975）、位 193 被置一（应清零）、IMUX_L0 到 CLBLL_L_A3 的固定边丢失；恢复原图后通过。

[第二次运行 53184073654](https://github.com/DreamZora/xumi/actions/runs/53184073654/job/164694181096) 在 `584511d4` 上用[原生搜索与独立复查](../tests/fabric_xc7_quota.rs)验证同一对 LUT：剩余两份配额时八组接法全部可用，仅剩一份时搜索拒绝，旧八解也都未通过复核。恢复配额后重新得到八解。[编制包与源表核对](../experiments/stage194/evidence/actions-53184073654/xc7-window.json)保留首轮三项故障，另检出缺少配额、错用 32,600 份、末站漏记占用和两处 RC 双驱动。四条 RC 的时延仍为空。

[复跑](../experiments/stage194/targets/README.md#单独编制-xc7-两瓦片子图)只需给制包端该目录；公开表另交检查端。本次子图不提供外围、跨区连接、35T 变体可用性或可烧写镜像。

[键值过滤器的帧交付](stage-194-xc7.md)已经把上述八种位置对从可达性检查推进到字节读回：两张表的真值、选源和 ECC 均从二十个 101 字帧恢复。98 份交付覆盖换值、三种子、两种入口和撤回。133 处重新计算 ECC 的单比特故障仍能检出。

[跨时钟区域的双向数据](stage-194-xc7-link.md)通过同一片内边界上的四张表和两条有向线路，50 份交付各回放 65,536 组输入，检出 270 处重算 ECC 的单比特故障。两区间传输的是组合数据，没有恢复出器件时钟树或封装脚。

## Cyclone V SE 5CSEBA6U23I7（仅 FPGA）

[三类电路实际共用的配置列](stage-194-cv-bank.md)，含原 880 字节与两层校验的 916 字节两种记录。以下局部观察仍按原始修订核验。

**封装为 U672。** [PT-5CSEBA6 v1.5 第 6 页](https://docs.altera.com/api/khub/documents/TtkskHU7pd5qqLe6zRuaKQ/content#page=6)才是 U23；第 1 页的 U484 属 U19。同一个 V11 在 U23 属 3B，在 U19 属 4A。[Mistral 料号](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/models.txt)将目标绑定到 `se120b / sx120f / I7`，同封装的 5CSEBA4U23I7 却是 `se50b / sx50f`。HPS 引脚不作通用 FPGA IO，启动和系统桥另验。

- **同名不同位。** [主线修订](https://github.com/Ravenslofty/mistral/commit/665cb3c249458018d34f9edac6fdccd43fe797c4)交换了 LAB 与 MLAB 三路选源和反相位置。旧表中 LAB 的 CLK0 选源位 (10,44) 在新版是反相位；按相同字段名复用会改变时钟行为。用父修订作反例。[#24](https://github.com/Ravenslofty/mistral/pull/24) 未合入，不能据此假定同一问题单中的 DSP 上半部端口也已修好。
- **可追踪到开关，尚不能签核时序。** 从 [sx120f 路由表](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4/data)的 SCLK.015.000.0000 追到[模式 6 表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-rpats.cc)，五个位中只有三个选择码有实际源。驱动表按 7 级列出六组温度样本，不能代替触发器建立/保持、PLL、线路负载及合法角组合。[封装表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pkg.txt#L742)中 V11 没有 AH17 所带的 `d` 字段；报告保留原值和缺失，不猜时间单位。
- **仍需补齐。** 裸片的列类型、有效行区间、PRAM 分段与例外区在[裸片常量](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc)，没有一张文本表可直接当成完整包。须独立核实 LAB/MLAB 可达模式、DSP 两层端口、时钟合法组合与片上存储语义。[RBF 读写](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L47-L118)可作外部参考；加载路径解压和重排位，不等于复核输入长度、帧校验、未识别位或恢复电路行为。

### 从扇区时钟跟踪到水平分支

[第二个原生子图](../experiments/stage194/targets/cv-window/device.toml)选用 sx120f 的时钟分支。两路 SCLK 各有三个来源，第二路的实际槽号是 0、2、3。若按列表顺序重新编号，RCLK.000.018.0021 会从码 4 变成没有对应来源的码 2。水平时钟两侧各有 25 个源，经两个缓冲级可以追到其中两个。其余 23 个源只保留真实入口，不补画上游。

[Actions 53174196056](https://github.com/DreamZora/xumi/actions/runs/53174196056) 的 [Cyclone V 步骤（`d5321c48`）](https://github.com/DreamZora/xumi/blob/d5321c4832213b347a6fefb2f765e9328836042340a0a2ab4940cdc6e6601e3a/.github/workflows/ci.yml#L144-L154)完成原生检查、编制和重新检查。[独立核验原件](../experiments/stage194/evidence/actions-53174196056/cv-window.json)记录 32 个 CRAM 坐标，四个选择器分别穷举 32、32、2,048、2,048 个码，共 4,160 个。六个扇区源到两条水平输出的 12 条局部路径均为反相。三种故障均在[预登记](../experiments/stage194/targets/cv-plan.md)的位置检出：空槽导致错码 2、第二级反相丢失、左侧 HCLK 默认误接 SCLKB2.015.018.0002。恢复原图后通过。

本轮后续的整机矩阵因实验读取器不识别具名开关键而失败。[时钟子图复跑](../experiments/stage194/targets/README.md#单独编制-cyclone-v-时钟子图)单独成立，未覆盖完整料号迁移、RBF 独立读回或时序签核。[ALM 表计算的上游实现](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/uarch/mistral/lab.cc#L918-L939)仍标注输入及输出反相疑问；需要独立的逐脚、逐路真值对照，不能把 LAB 掩码的位置表直接当作逻辑函数。

[后续实际配置](stage-194-cv.md)将原表中的六个片内来源接到两个水平输出。直接声明与编制包各交付 36 种组合并撤回，读取四字节就能恢复每条线和极性。逐一翻转 32 个选择位均被检出。上游 V11 还需要 PRAM 选源信息，不能把两个 RCLK 输入当作两个独立封装脚。

[双五输入表和跨区数据](stage-194-cv-logic.md)另经公开位表独立复查。ALM 0 和 5 行坐标方向相反，两半共用地址位。跨区题的两条 H3 数据线占两份容量，三条时钟分支中两条共用前五个开关。没有从地址输入端的逻辑电平推断 GOUT 和 GIN 实际极性。

## Titanium Ti60F225C4

[Efinix 型号表](https://www.efinixinc.com/shop/ti60.php)和[套件手册 v2.0](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.0.pdf#page=17)支持选择 FBGA225、商规速度级 4。锁定的 [LiteX-Boards 平台](https://github.com/litex-hub/litex-boards/blob/a32bc4da10e4eaf23ca2434d95d466533dfa0131/litex_boards/platforms/efinix_ti60_f225_dev_kit.py)却声明 C3。其 B7/A7 是检查[差分时钟漏接](https://github.com/litex-hub/litex-boards/pull/932)的板级样本，不能替换目标料号、给 C4 提供时序或导入为器件默认接线。

[Ti60 v3.7 第 5–7 页](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=5)说明 60,800 个 XLR 中 14,720 个可作移位寄存器，也有 3+2 输入分裂模式；[第 61 页](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=61)说明配置通道。现有材料不能把这些数量还原为坐标和共用约束。仍需核实内部时钟可达性、逐站 XLR 模式和走线共存条件、逐开关 CRAM 位、C4 角、完整原语模型及独立镜像解码。不能把逻辑单元折算系数、开发套件连线或[自建压力图](studies/fabric-vendors.md#efinix逻辑占用后还能不能走线)当器件包。

[完整封装表与分频灯](stage-194-ti60.md)已逐个核对 F225、F256 的 225、256 个坐标和设计所用信号。F225 板上参考 B2、低有效按键 K13 与两个蓝灯 K14/J14 已有依据。单独把 F256 的 K14 用在这里会把输出接到 CDI20。合并 RTL 已按 25 MHz 核验分频、换脚与停高时的异步复位；厂商布局与片内时序没有实测。

[共用后分频和反馈计数](stage-189.md#相同的输出频率不同的内部频率)已把 Ti60 公开频率窗口纳入数字模型。相同输出 100 MHz 不代表 VCO 和后分频输出都合格。实际计数器取值、连接关系和配置位需另验。

## 交给冻结入口的材料

1. **来源和权限分项。** [X-Ray DB](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/LICENSE)标示 CC0 1.0，[Mistral](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/LICENSE)为 BSD-3-Clause，LiteX-Boards 依据上述文件头为 BSD-2-Clause。公开手册仅用作事实对照。正式制包须逐来源核对适用范围、声明与再分发条件，不能从一个目录的许可推导其他材料许可。
2. **数据作者**提交具名模板、稳定身份和适用范围，按裸片→变体→封装→速度级显式绑定；每个例外到原始记录可追溯。物理地址须支持有符号别名位移、分区列长、非连续位序和跨瓦片占用。每个可选源要有方向、选择码、默认导通条件、模型索引及可定位的写集。找不到映射或声明无效要先拒绝，不能凭默认码推断连接。冻结的制包入口只消费数据，不移入本实验的解析代码。
3. **独立验证方**另备原语行为与引脚预期。Yosys `890d930490ade901aa9cd5f9406ac8a476d7964f` 的 [LUT6_2](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/xilinx/cells_sim.v)、[ALM](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/intel_alm/common/alm_sim.v)、[EFX_LUT4 与 FF](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/efinix/cells_sim.v)可作部分数字对照；不覆盖每种物理模式、共用资源和初始化。冻结后逐目标对三类实际电路改真值、换脚、撤回；只给读回方实际镜像与独立资料，按真实引脚重建连接、状态和每次交付。不能使用生产网表、预制外围或同一套生成表的往返代替独立证据。

## 从局部逻辑推进到存储

[Artix-7 地址级联和块 RAM](stage-194-xc7-storage.md)现已覆盖上邻、下邻、本地和混合接线。84 份原生交付从两段 101 字帧恢复了 18,432 个初值位和模式。将全一稿的最后一个 RAM 内容帧换成具有正确纠错字段的零帧，首个错误出现在第 1,016 行。这项验证不包含时钟及控制脚的物理扇出、封装或装载命令。
