# 安路 EG4 与 YADAN：从器件描述到第一块可实测的板

2027-01-01 · Xumi 0.1.0-alpha.1，源码 [`56bc0bfe`](https://github.com/DreamZora/xumi/tree/56bc0bfe3e5db8f207469db8021d38f14109d7c857b75a1813a5757e7ad6f2a1) · [第 184～197 阶段](../roadmap.md#第-184-至-197-阶段)

**首个新增实器件目标选 EG4S20NG88（QFN88），首块实板候选选 YADAN。** 同一片上的两类逻辑块可用不同资源实现同一个函数，也能与分布式 RAM、进位链或寄存器竞争。它能同时检验只换描述、九档优化和厂家性能对照。现有 iCE40、GateMate 继续做无板卡回归。

## 器件包和板级约束必须分开

按 [YADAN 文档修订 e46b5c2](https://github.com/CSY-tvgo/YADAN-Docs/blob/e46b5c232f39bb280ff66d040222cb41744ed3d1/docs/source/chap1.md)、[v1.0.1 原理图第 3 页](https://github.com/CSY-tvgo/YADAN-Docs/blob/e46b5c232f39bb280ff66d040222cb41744ed3d1/docs/source/attachments/Schematic_YADAN_v1_0_1_20211228_B.pdf)及[安路 DS301 v2.7.8，第 12～14 页](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=15)核对。另按本地 `EG4S20NG88_PINLIST.xlsx` 同名表的 **Number 列**查封装脚，不能按行号猜脚号。下列为板级设计依据，尚未确认用户手头 PCB 的修订和所选时序档。

| 板级用途 | 封装脚与器件复用功能 | 验收时的区分 |
| --- | --- | --- |
| Y1，24 MHz | P34，Bank 3，`IO_B7_3,GCLKIOB_5` | 明确输入频率 24 MHz，传播到实际时钟网络。能接时钟的其他脚不代表连着这颗晶振 |
| 用户灯 LED6 | P23，Bank 3，`IO_B1_3` | 高电平点亮；与扩展排针共用，实测前确认外接负载 |
| 按键 | P50 / P51，Bank 5 | 按下为低。由板级顶层同步、转换极性；首轮选 P50，不把机械按键直接当逻辑时钟 |
| 下载状态灯 | P8，`IO_L3_1,DONE` | 低电平点亮并承担配置状态。首轮保留，不用它证明用户逻辑正确 |
| 串口 | FPGA 发 P52、收 P54 | 第二轮独立读回计数及错误码；与下载通道区分 |

芯片数据定义引脚能力、复用条件与合法电平。板描述只指定实际供电、晶振、接线、极性和外设占用。程序、标准库和通用器件包都不应知道哪个脚叫 LED。对照换脚时，数字试验可以改映射，板级检查必须拒绝占用保留脚或仍声称接原板灯。

**两项容易误读的规格。** [板卡介绍](https://docs.yadanboard.com/zh-cn/latest/chap1.html)写 23,520 个等效 LUT4 和 3 个 PLL；[早期手册 v1.4](https://dl.sipeed.com/TANG/Premier/HDK/Datasheet/EG4S20_DataSheet_V1.4.pdf#page=4)也列 3。现用 [DS301 表 1-1 和修订记录](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS301_EG4S20_Datasheet.pdf#page=5)说明 v2.0 已改按 LUT4/LUT5 物理数量统计；v2.7.8 及 [DS303 v1.4 表 3-1](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/器件概览/DS303_Eagle_FamilyOverview.pdf)均列 19,600 个 LUT、19,600 个 FF、16 个全局时钟和 4 个 PLL。按新资料登记器件总量，**不承诺 P34 能同时驱动四个 PLL**。验收时从具体变体、封装、时钟源和可用站点重建可达集合，再与 TD 对照；没有可达性证据时不分配。不能从旧表推定实板换过硅版本。

## 让真实物理结构决定选择

DS301 第 3 页将核心架构指向 EG4X20。以下按[安路资料中心](https://www.anlogic.com/support/tools-downloads)的 DS300 v3.9.8（印刷页码）、UG301 v1.5 和技术笔记核对。表中为待运行的判据。

| 约束来源 | 一个必须能推翻错误描述的实验 |
| --- | --- |
| DS300 第 4～9 页、表 2-1-1；UG301 第 38～45 页 | 一个 PFB 含两个 MSLICE 和两个 LSLICE。固定同一六输入函数，先只开放两个 M，再只开放一个 L；两种实现都要穷举 64 行。加入 16×4 分布式 RAM 后复查 M 和写控制占用，只能选仍可达的实现或另找位置。两个 L 可合成七输入函数；一个 L 拆出的多个函数不附赠额外触发器和任意出口 |
| DS300 第 7～9 页 | M、L 各有纵向进位链。强制跨块的进位时，故意断开中间专线，必须改用有真实出口的另一条路径或拒绝。分布式 RAM 同步写、异步读；锁存写址与读址冲突时不能保证旧值 |
| DS300 第 10～24 页；TN308 v1.3 第 15、23 页 | 9 Kbit 简单双口的 18 位写、9 位读可作一块候选；改成 8 位读就不允许直接映射为同一块。32 Kbit B 口 `web` 的写极性在两份资料中相反：先用 A 口写哨兵，B 口分别给 0、1 和不同数据，再由 A 口分时读回。区分原语脚、反相配置和封装层；取得对应模式独立模型或实测前，禁用有争议的映射 |
| DS300 第 24～32 页、表 3-2-2 | IOCLK 的直达范围不能当作全局网。24 MHz 参考钟除以 3 后，鉴相器输入 8 MHz，低于 10 MHz 下限。即使整数参数合法、算出目标频率也应拒绝。另验参考钟约束缺失、共享 VCO、多输出与动态移相完成握手 |
| DS300 第 32～36 页 | 一块可做一个 18×18 或两个 9×9 乘法，两路按操作数侧共享符号控制。一路全有符号、另一路全无符号不能原样合并；共同控制时才检查能否打包。必须另计累加逻辑、寄存器和实际延迟 |
| DS301 表 1-1、第 4 节 | NG88 的合封 2M×32 SDRAM 不属于片内 ERAM 池。切换到不带 SDRAM 的 BG256B 应在绑定前拒绝继续使用该硬核。接口能接通不能替代刷新、读写时序和数据保持验证 |

### 九档最先要回答的问题

用有可替换逻辑分解的多输出电路，叠加 RAM 和高扇出负载。固定预算，先比较相同候选集，再让各档引导搜索。面积档是否留下更多可用物理位置？时序档是否值得多用组合逻辑换取更短的实际路径？均衡档能否避开快耗尽的 M 位置、时钟线或时序余量？逐种子报告实际 M/L 子资源、出口、共享控制、RAM、硬乘及建立/保持，不把等效 LUT4 和物理槽相加。条件穷尽后只有一种合法映射，九档都须选它。

## 目前到哪一步

- **资料已有。** 本次读取资料根下的 `EG4/`、`SWUG/`、`boards/YADAN/YADAN-Docs/` 和 `TD_Release_2026.2_SP1_NL/doc/`。分发包列有 `arch/eagle_s20.db` 与 `sim_release/eg4/`，其中 32 Kbit 物理模型有保护标记。文件存在不能证明 Xumi 有可用的开放数据、模型能运行或获准转发。向受信任的验证任务显式提供所需材料，不把安装目录、授权文件、模型或本机绝对路径带进包和公开 CI。
- **公开资料有起点。** [Project Tang 的器件行](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L32-L45)区分 `eagle_s20/QFN88` 和 `eagle_20/QFN88`。前者列 1,259 帧、每帧传输 3,904 位、数据库 3,892 位。按[帧说明](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/docs/architecture/bitstream_format.rst)，主帧负载为 1,259 × 488 = 614,392 字节，不是整个文件长度。每帧差 12 位，不能假设都是零或都可配置。
- **原生交付尚缺证据。** 同一修订的[读取器](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/libtang/src/Database.cpp#L104-L155)还需要逐位置和逐类型位表，[源码树](https://github.com/mmicko/prjtang/tree/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4)没有成套交付这些表。先取得可用且来源明确的站点、开关、控制位、时序和帧数据，再用独立解码验证。不能只凭型号表或厂商生成的位流宣称 Xumi 已支持。仅有 [Yosys 黑盒端口](https://github.com/YosysHQ/yosys/blob/main/techlibs/anlogic/eagle_bb.v)也不够。

## TD 对照与 YADAN 实板分开验收

[TD 数据核对](../stage-197-tddata.md)交叉确认了五脚的 bank 和复用角色。[全器件邻接](../stage-194-eg4-graph.md)包含重复端点，不能代替逐开关配置。

**厂家基线。** [TangDynasty](https://www.anlogic.com/product/software/1.htmlTangDynasty) 安装包附带的 `release_note.pdf` 第 6～9 页为 2026.2_SP1（6.2.3，218141）。运行时另记录程序实际构建、所用库、器件和参数。按 `TD_User_Guide_V6.2.pdf` 第 253～254 页 EG4 列，从默认、`AreaOptimize`、`LogicLevelOptimize` 配 `TimingHigh` 开始校准；拥塞和运行时间策略另计。不套用别的系列预设，不把一套厂家设置强行对应到三个等级。

按 SWUG105 TD2026.2 记录 `optimize_rtl`、`optimize_gate`、`legalize_phy_inst`、`place`、`route`、最终时序与 `bitgen` 的实际边界；保存 gate/place/route 三次资源与质量报告、全部有效设置和每次重试。检查漏约束 PLL、未计时路径和非法受限 I/O。按 SWUG103 TD2026.2 多种子章节保留全部结果，不用最优一轮代替总体。TD 只作独立对照；[性能判据](fabric-benchmark.md)与其他厂家相同。

**板上第一题。** 复用 [Blink](../../examples/blink/compare/Blink.xum)，只在板级配置中取 `CLK_HZ = 24_000_000`、`BLINK_HZ = 2`，不改通用示例的 50 MHz。以同步复位释放后的第一个工作上升沿为第 1 拍，半周期 6,000,000 拍，计数 23 位。第 5,999,999 / 6,000,000 / 12,000,000 拍灯应灭 / 亮 / 灭。另测中途复位、提前一拍、误用 50 MHz 和反相；板上用独立时间基准查 250 ms 高、250 ms 低，不能靠肉眼判一拍之差。

**现状：有板，实测 `not_run`。** 先完成无板卡数字验证、独立镜像恢复和电气约束复核。实测前由维护者确认实物版号、外接负载、连接、可中断窗口、原程序恢复方法并另行授权。按 [YADAN 下载说明](https://docs.yadanboard.com/zh-cn/latest/chap4.html)首轮只计划易失 JTAG 配置，先确认恢复，再做串口计数和存储测试。两片 Flash、持久配置和启动路径不在此轮范围。厂家镜像与 Xumi 镜像分别记结果，不能相互代签。
