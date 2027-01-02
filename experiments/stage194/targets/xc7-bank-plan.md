# XC7A35T：把片内过滤器放回 FDRI 全地址序列

基线 `80691479`。公开回归，沿用[原过滤器、约束和独立预期](xc7-transfer-plan.md)，改用 [X-Ray DB 0a0addedd73e7e4139d52a6d8db4258763e0f1f3 的 xc7a35tcpg236-1](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1) 的整份 `part.json`。目标是确认局部修改跨越无关帧后仍准确落位；**覆盖的是帧地址，不是全部器件功能。不可烧写。**

## 判据与故障

1. [地址递进](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/part.cc#L33-L65)按配置总线、上下半区、行、列、次帧排序。先 CLB_IO_CLK 后 BLOCK_RAM，各自依次为上 0、上 1、下 0。分别应有 1,532、1,320、1,532 和 384、256、384 帧；全部 134 列共 5,408 条实帧。**零帧互换看不出字节差异**，须把编制结果逐条对照独立地址表；错误列址即使仍唯一也不能算对。
2. 按 [X-Ray 的插帧规则](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L80-L105)，每段结束补两帧，包含最后一段；列边界不补。每帧 101 个 32 位大端字，字 50 低 13 位为 [ECC](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/ecc.cc#L18-L49)。载荷 2,189,680 字节。破坏垫帧、校验或截断，读取端应拒绝；修改未投影数据后重算 ECC 仍应由独立预期检出。
3. 原片内投影为地址 `0x00400110…0x00400123`，对应从零计数的字节区间 `[1189376, 1197456)`，不包含原观察窗收尾的 808 字节。直接读声明和仅用编制包都要从交付字节恢复真实选路与两张表；对 CODE=8、9 核对 256 行输入。变更只应影响次帧 34 和 35 的字 51 位 15 及各自 ECC。撤回后恢复原字节。

[第 191 阶段的 I/O 补写风险](../../../docs/studies/pir-regressions.md#从上游问题到-xumi-判据)仍在：本题没有封装接脚和 I/O 标准选择，不能触发同组 STEPDOWN，也不请求可选 PUDC_B 上拉。该料号目录没有 [X-Ray 查找的 required_features.fasm](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/db.py#L98-L108)。其余位置零填充仅作地址对照，不据此推断合法默认值。没有 FAR 命令、外围、时序或上电验收。
