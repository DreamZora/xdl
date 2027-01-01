# 第 194 阶段公开资料核验：先固定料号、来源和首差

2027-01-01，Xumi 基线 `f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c`。
以下是**公开的资料检查**，不占[冻结后只换数据迁移](../../../docs/roadmap.md#从算法改进到厂家对照)的保留题。核验程序只能读下列公开修订；
不得执行上游代码、借用工程镜像或生成给生产路径使用的器件包。每个目标单独记录输入、拒绝原因及恢复；缺文件、解析失败、预期拒绝失效或首差不符要使检查失败，仍尝试其余目标。

| 数据 | 锁定修订 | 用途 |
| --- | --- | --- |
| [Project X-Ray DB](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7) | `0a0addedd73e7e4139d52a6d8db4258763e0f1f3` | Artix-7 瓦片、引脚、帧和特征 |
| [Mistral](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4) | `665cb3c249458018d34f9edac6fdccd43fe797c4` | Cyclone V 型号、封装、局部配置、时钟通路与驱动数据 |
| [Mistral 父修订](https://github.com/Ravenslofty/mistral/tree/e8616717ba758d7515a77fdeb8d7ef53f3ac5471/data) | `e8616717ba758d7515a77fdeb8d7ef53f3ac5471` | LAB、MLAB 真实旧错误 |
| [LiteX-Boards](https://github.com/litex-hub/litex-boards/blob/a32bc4da10e4eaf23ca2434d95d466533dfa0131/litex_boards/platforms/efinix_ti60_f225_dev_kit.py) | `a32bc4da10e4eaf23ca2434d95d466533dfa0131` | 仅检查 Ti60 板级约束和异速级反例 |

## Artix-7：共享网格不能替代料号和位表

- `xc7a35tcpg236-1` 的器件是 `xc7a35t`，网格为 `xc7a50t`。核对 W5（34、MRCC）和 U16（14）落到实际站点。
  [X-Ray #2573](https://github.com/f4pga/prjxray/issues/2573) 报告错配部件文件仍产出镜像。换同封装的 `xc7a50tcpg236-1/part.json` 必须在 IDCODE 处拒绝（56803475 而非 56807571）。
- 对 `CLBLL_L_X2Y25` 的 `SLICEL_X0.ALUT` 检查 64 个索引。帧基址 `0x00400100`，列 2，36 帧，101 字帧中瓦片从字 51 开始。地址 i 的帧增量按 `(i[3], i[0])` 取 32、33、35、34，字内位为 `15 − 4 × (i >> 4) − ((i >> 1) & 3)`。仅删 `INIT[63]`，型号和列长都不变，必须拒绝该索引缺项，恢复后第 63 项仍落在 `0x00400122:51:0`。
- [X-Ray #2574](https://github.com/f4pga/prjxray/issues/2574) 在另一料号报告单站别名可写到邻站。对本片 `LIOB33_SING_X0Y0`，以别名起点 2 字换算模板位。Y0 上拉涉及字 0 中的清 28、置 30 和另一帧的置 29；直接套模板 Y1 会落到字 −1，必须拒绝，不能环绕到 100。
- [X-Ray DB #16](https://github.com/f4pga/prjxray-db/pull/16) 提议增补固定边。交叉检查 LIOI3 的 `IOI_IMUX_RC0…3`：四条边都应存在于拓扑，RC2、RC3 有 `always`，RC0、RC1 在 ppips 和 segbits 都缺。单列缺失和空延迟，不能按邻边补写或按零延迟签核。

## Cyclone V SE：从型号到配置位置

- [PT-5CSEBA6 v1.5 第 6 页](https://docs.altera.com/api/khub/documents/TtkskHU7pd5qqLe6zRuaKQ/content#page=6) 的 U23 是 U672，V11 属 3B，AH17 属 4A。核对 `5CSEBA6U23I7 → se120b → sx120f`、672 个球位、两脚与 IOB 的联系。换同封装的 `5CSEBA4U23I7` 应在变体处拒绝，不能只查封装。
- LAB 的 `lut_mask` 有 64 个互异局部位，首末分别为 (2,5)、(17,7)。[Mistral #24](https://github.com/Ravenslofty/mistral/pull/24) 报告了把选源与反相位置互换的错误，主线另有[改动](https://github.com/Ravenslofty/mistral/commit/665cb3c249458018d34f9edac6fdccd43fe797c4)。分别交给检查器两份旧表；LAB、MLAB 的 CLK0 选源应首先暴露 (10,44)≠(6,45)、(3,44)≠(2,45)。恢复后查全三路选源和反相位置。
- 区域时钟 `SCLK.015.000.0000` 在 sx120f 路由表使用模式 6、基址 (1472,1156)。核对三个源与选择码 1、2、4，默认 16 不得当成已接入源；删占用槽 1 的区域时钟源必须报缺。查同节点驱动、线路和 7 级驱动模型；模型数据存在不代表 STA 覆盖完整。

## Titanium：板级连线不能提供器件时序

按 [Ti60 F225 套件手册 v2.0](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.0.pdf#page=17) 固定 `Ti60F225C4`。
仅静态读 LiteX-Boards 平台文件，拒绝将其 `Ti60F225C3` 当作 C4；没有 C4 模型时此缺口保留。
按 [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932) 核对 HyperRAM CK/CK# 为 B7/A7。
只去掉 CK# 必须报缺腿，恢复后两球仍须不同。双腿存在不证明 PLL、DDR 时序或 XLR 的任何位映射。

## 签收边界

反例后用原始输入重查相同判据。固定上游本就有的缺口必须如实报告，不能为使检查通过而给缺项赋值。
[迁移合同](../../../docs/roadmap.md#从算法改进到厂家对照)仍要求冻结程序和制包入口、独立数据作者、逻辑/换钟或硬块/跨区三类电路、改真值/换脚/撤回和从实际镜像字节独立恢复。无论公开检查结果如何，三行均未达到迁移验收条件。
