# 公开输入追加登记：从两个真实瓦片读取 8 张表与 48 条局部通路

基线 `aa5da2dc`。上轮 [Actions 53167709465](../evidence/actions-53167709465/targets.json) 只查 X0 的 A LUT；本项另行登记，不倒算入上轮。仍用 [X-Ray DB 0a0added](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)。输入为 `xc7a50t` 网格的 `CLBLL_L_X2Y25` 和右邻 `INT_L_X2Y25`。只提交独立于设计的 schema 2 **内部子图**，不能赋予真实型号、伪造边界 pad、当成完整的 35T 或 50T 包。不做实片传输、签核或生产读回。

- [两张瓦片表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json)共用帧基址 `0x00400100` 和字 51、52。取 minor 20…35 的这两个字作为 1,024 位观察窗；窗内地址 `64 × (minor − 20) + 32 × (word − 51) + bit`。未取到的配置不能据此认定为 0。两站 X0/X1 各有 A、B、C、D 的六输入 O6 模式，按 [ALUT 预期](plan.md) 检查 512 项。X1 的帧序比 X0 少 6，A 至 D 每次增加 16 位。X0.A 的 INIT[8] 在窗内 975，INIT[9] 在 911，交换二者要在第 8 行拒绝；不能只检查唯一性。
- [ppips 规则](https://f4pga.readthedocs.io/projects/prjxray/en/latest/dev_database/common/ppips.html)中的 `hint` 不提供无条件直通，误用会重现 [Interchange #76](https://github.com/chipsalliance/python-fpga-interchange/issues/76) 的方程风险。逐项以 site_pins 接 LUT，`always` 接 8 个输出和 48 个输入；按 `tileconn` 的 (1,0) 线对共用导体。只取 `LOGIC_OUTS_L8…15` 到 `IMUX_L0…47` 的直接可编程边，核对开关方向和每项清零、置位。得到 112 根线、104 条边，其中 48 条为可编程边，每条写 5 位。反向不可凭对称性添加。
- 独立核对 `CLBLL_LL_A → LOGIC_OUTS_L12 → IMUX_L0 → CLBLL_L_A3`，中间开关应写 1、129、257、321，清 193。把清零改为置位须在 193 处拒绝；删掉最后一条固定边须在 `IMUX_L0 → CLBLL_L_A3` 处拒绝。还原后再按公开表检查整组。四个延迟数原样留在证据，不把它们当成对应 35T −1 工作角的全路径时间。
- 由独立检查器对照公开表和提交的纯数据，不在运行时生成包。原生入口以相同原件执行检查、编制和再检查；不能额外传入提取代码或工具。实际电路的边界引出、跨区时钟和镜像仍须按[迁移合同](../../../docs/roadmap.md#从算法改进到厂家对照)另验。
