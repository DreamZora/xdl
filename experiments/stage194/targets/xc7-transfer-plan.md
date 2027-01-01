# Artix-7：从 101 字帧读回相邻瓦片的两级匹配电路

2027-01-01，Xumi 基线 `9f16e7eb`，公开验证，不计独立保留题。沿用[两瓦片来源](xc7-plan.md)和[配额](xc7-quota-plan.md)。旧的 128 字节窗口不变。本项另给出源码、芯内边界和纯数据描述；Xumi 原生生成连续帧数据，独立方从交付字节和上游表恢复行为，再与实际布局对账。

## 先判定覆盖范围

- [X-Ray DB `0a0addedd73e7e4139d52a6d8db4258763e0f1f3`](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)，CLBLL_L_X2Y25 与 INT_L_X2Y25。SLICE_X0Y25 和 SLICE_X1Y25 各四张 A…D 的 O6 表。边界是 IMUX 和 LOGIC_OUTS 的内部导体，用导体名作约束；不提供封装球位、虚设时延或预制外围。
- [Interchange #76](https://github.com/chipsalliance/python-fpga-interchange/issues/76) 与 [nextpnr #706](https://github.com/YosysHQ/nextpnr/pull/706) 的教训是不能把站内 LUT 直通当独立连线。只用 [ppips](https://f4pga.readthedocs.io/projects/prjxray/en/latest/dev_database/common/ppips.html) 的 `always` 和 [INT 位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L489-L512) 的有向选择。首轮只列同片八个 O6 的来源；这次独立解码另查各使用的 IMUX 全部来源，包括 minor 16…19 的选择。校验正确的窗外来源也要拒绝。
- 取 `0x00400100` 的 minor 16…35，共 20 帧，每帧按上游坐标保留字 51、52 的表和选择位。未投影位置用零占位，**不代表真实器件的复位值或合法全片配置**。各帧 101 个 32 位大端字，ECC 在字 50 的低 13 位，按 [X-Ray c9f02d85](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/ecc.cc#L17-L60) 独立复算，对照[分段边界与奇偶回归](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/tests/xc7series/ecc_test.cc#L13-L26)。在这次截取的帧组末尾按[传输末尾规则](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L73-L96)附两帧全零。共 8,888 字节，不含 FAR 写命令和传输包，不是可编程文件。

## 电路与独立预期

两个选择位 x、y 只能有一个置一，且低六位键值 key 不等于保留值 CODE 时，输出才为真。输入序号 `4 × key + 2 × y + x`。遍历 256 项，CODE 取 8 与 9；两份逻辑的首差应在第 33 行（从 0 起），输出从 0 改为 1。每份 126 个真值。先核对源级仿真，再分开查物理结果。

1. 第一张 LUT 依次在 1…6 脚接键值低到高六位；第二张 1、2 脚接 x、y，第三脚接第一张 O6。A 可接另一侧 A、B，D 可接另一侧 C、D，双向共八组。每组分别按种子 1、7、41，直接读描述和仅交接编制包，两种保留值。应得 16 种不同配置，种子与交接不应改变字节。每份另枚举第二张表三个未用脚的 8 种电平，输出都须一致。
2. 源表除 CODE 行外全为 1，接收表为八组 `60`（每组第 5、6 行为真）。由 [ALUT 表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L13-L76)，X0.A 的 8、9 行分别落在 minor 35 和 34 的字 51 位 15。换 CODE 只应改变这两个数据位和关联 ECC。X0.A → X1.A 的 LOGIC_OUTS_L12 → IMUX_L0 需写 minor 20、22、24、25 字 51 位 1，清 minor 23 同位；单独的置位字应为 2，对应 ECC 为 `09c1`。
3. 破坏长度、填充、校验，分别报首错。只改 IMUX_L0 的必清位使开关断开；另改为合法但错误的 LOGIC_OUTS_L0 选择码。重算 ECC 后仍须检出。对 X0.A → X1.A 的原始交付逐一翻转两端 128 个真值位和 5 个选择位，修复 ECC 后检查失配或断路。恢复原交付后再次读回。
4. 另用生产入口要求不可达的 X0.A → X1.C、错绑 CPG236、强制无时序模型的选档，必须分别拒绝且发布目录不存在。撤回后按原两种入口复交付，镜像不变。

用 GitHub Actions 的 `validation=pir` 在独立进程运行，输入和制包不得依赖参照表的检查程序。保留首差和原始交付；时序、板级连通、全片镜像与厂家性能另行判断。
