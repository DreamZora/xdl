# Artix-7：同时交付两条反向的跨区数据通路

第 194 阶段公开题，基线 `886fe7ae`。限定为 [X-Ray DB 0a0addedd73e7e4139d52a6d8db4258763e0f1f3](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7) 中 35T 与 50T 共用网格上的五块瓦片。沿用[原逻辑配额](xc7-quota-plan.md)和[独立 ECC 算法](xc7-transfer-plan.md)，不修改 Xumi。生产只用静态声明和显式输入，不能从参考程序补路径。

## 如何防止跨区虚接

[X-Ray #25](https://github.com/f4pga/prjxray/issues/25) 曾有 `tileconn` 误连，[#26](https://github.com/f4pga/prjxray/pull/26/files) 修改瓦片邻接生成。按[修订 c9f02d85 的类型与坐标检查](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/connections.py#L36-L69)，这里不能按 `Y` 编号相邻直接连通。单侧的线对也不说明穿越方向。必须同时核对[邻接](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json)、[常通标志](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_brkh_int.db)、[方向](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_BRKH_INT.json)和两端[真实选择位](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db)。不把 `hint`、`default` 当作额外常通边。

- 南端 `CLBLL_L_X2Y49`、`INT_L_X2Y49` 在 X0Y0，网格行 105；北端同列 Y50 在 X0Y1，行 103。行 104 是 `BRKH_INT_X2Y49`，两个固定开关方向相反。向北跨区走 NR1BEG0 → NR1END0（BRKH 内 `NR1BEG0` 接 `NR1BEG0_SLOW`）；向南走 SL1BEG0 → SL1END0（`SL1END0_SLOW` 接 `SL1END0`）。这是跨两个时钟区域的组合数据，不是时钟网络。
- 每端提供 X0、X1 两个 slice 的 A 表 O6。X0 作发送时，出线是 LOGIC_OUTS_L12，向北开关置 minor 10、13 的局部位 7，向南置同两帧的位 9；改 X1 作发送则用 L8、minor 10、14。接收表第三脚为 IMUX_L0（X1）或 IMUX_L1（X0）；向北置 minor 16、23、24、25，清 22；向南交换 22 和 23 的要求；局部位分别为 1 或 9。
- 各取一列 36 帧，按[上半后下半](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/part.cc#L35-L53)依次排列 `0x00000100` 和 `0x00400100` 起的片段，分别占用字 0、1 和 99、100。各段末附[两帧零](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L73-L104)，共 76 × 404 = 30,704 字节。每帧 101 个 32 位大端字，字 50 低 13 位为 ECC。段外留白不表示复位值；不含 FAR 命令、外围、整片帧、速度角或封装引脚，不能上板。

## 预期和反例

1. 双向告警：南北各有六位状态和本地使能、确认。仅在本地使能且未确认、对岸状态不等于正常码时告警。南端正常码由 9 改为 41，北端固定为 21。两端都使能、未确认，南报 9、北报 21 时北侧告警从 0 变 1，南侧仍为 0。两版均先核对源级全部单向输入组合及同时交付，再从实交字节恢复每个方向并检查 65,536 行组合及各接收表未用三脚的全部电平。
2. 原始绑定两端均由 X0 发送，X1 接收；分别翻转一端或两端的角色。四种绑定 × 两版逻辑 × 三种子（1、7、41），每种直接读声明和只交编制包，另用两入口撤回。应有八份不同帧内容。每个发送表除正常码行以外全为 1，接收表每八行为 `20`（第 5 行为真）。换码只改下半字 99 的位 15、7 及关联 ECC；X0 对应 minor 34，X1 对应 28。每份必须同时查到两条有效跨区路径及全部被激活的 INT 选择，不能借用生产布局猜选源。
3. 在原始交付上逐次翻转四表 256 位、两方向各 7 个选择位，重算 ECC 后应定位到行为错误、无源或误接。另验合法码接错发送端、额外激活一个选择、两区片段互换、中间填充删除或污染。把北向桥方向写反须使生产拒绝；错误引脚、无早晚模型强制选档也须拒绝且不发布。撤回后原镜像恢复。

用 GitHub Actions 的 `validation=pir`。沿用 [XC7 核验入口](xc7-transfer/README.md)，本项单列原件、修订与首差；不合并旧题计数，也不代替[整片迁移](../../../docs/roadmap.md#从算法改进到厂家对照)。
