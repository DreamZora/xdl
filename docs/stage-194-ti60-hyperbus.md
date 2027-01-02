# Ti60F225C4：从 22 个球位到 x16 HyperRAM 读写

[复跑](../experiments/stage194/ti60/hyperbus/README.md#运行) · [板级连接](../experiments/stage194/ti60/hyperbus/pins.md) · [接收判据](../experiments/stage194/ti60/hyperbus/wire.md) · [原分频与复位工程](stage-194-ti60.md)

**CK# 有互补波形，还要让存储器选择差分模式。** [原理图 v1.4 的 U14](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=11)标为 W958D6NW。[数据手册 A01-007 表 11](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=24)给出的 CR1[6] 复位值为 1，即单端。初稿 `a71694d3` 漏了寄存器写入。修正后的 [Xumi 控制器](../experiments/stage194/ti60/hyperbus/hyperbus.xum)每次解除复位都等满 150 µs，发送 `60 00 01 00 00 01 ff 81`，再允许上层访问。配置写入紧随命令地址，不等存储阵列的读写延时。

## 三种会被简单回读漏掉的错误

1. **套错封装。** [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932)补了漏接的 A7。即使 A7 接上了也要核对封装：[引脚表 v1.1](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx)中 F225、F256 的 B7 都是时钟正端，负端却分别在 A7、C7。[板级声明](../experiments/stage194/ti60/hyperbus/board.toml)按 F225 选 B7/A7。独立核对覆盖两个时钟区，T0 用 13 个球，T1 用 9 个。锁定版 LiteX 的 C3 只核对球位与电平标准，不借用其速度级。
2. **主机提前驱动。** 读写双方驱动相同电平时，仅比较线值可能看不出总线冲突。[接收端](../experiments/stage194/ti60/hyperbus/wire.sv)在检查线值之外还查主机输出使能。两次初始化的从端分别给出 RWDS=11、00，主机必须始终释放两根 RWDS，配置字不变。
3. **掩码互换。** 两个字节全写时，交换选通仍可能回读正确。对字地址 `0x71ad35` 先完整写入并读回 `deadbeef`，再以字节使能 `1001` 写 `5ac38124`。高、低半字的屏蔽分别为 `01` 和 `10`，结果应为 `5aadbe24`。错接只施加在 FPGA 一侧，接收端不跟着换序。

## 数字验收

[Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404/job/165106361717) · [受测源码 b8f04b7f](https://github.com/DreamZora/xumi/blob/b8f04b7f200c143107c438f57d84cf327f44d7a753a3f26c6f08b3200cfb8757/.github/workflows/ci.yml#L228-L235) · Xumi 0.1.0-alpha.1 release，Rust 1.99.0，Icarus Verilog 12.0，Ubuntu 26.04。三组数字检查通过。

- [封装核对](../experiments/stage194/ti60/hyperbus/evidence/53313691404/report.json#L9-L288)确认 22 个球位，21 个错误均被拒绝。只把 F256 的 A7 行带入 F225 就会把 CK# 指向 CLK5 负端；另占 C10 会与 DQ12 冲突。
- [原生解释](../experiments/stage194/ti60/hyperbus/evidence/53313691404/report.json#L289-L307)检查 32,815 拍。第一笔写在第 65 拍后被复位中断，不返回完成信号。重新配置后，16 组字节使能各一写一读，另有延时提示错误、两次读选通错误和一次正常读。共 36 次应答，其中 3 次按预期报错。保留单端设置的错稿在样本 15,036 输出了 `c1` 而非 `81`；读半字顺序颠倒在样本 30,295 首次失败。
- [导出 Verilog](../experiments/stage194/ti60/hyperbus/evidence/53313691404/core.v)和[源码映射](../experiments/stage194/ti60/hyperbus/evidence/53313691404/core.v.map.json)通过复核。[三态接线](../experiments/stage194/ti60/hyperbus/evidence/53313691404/pins.vh)连至独立接收端，[六种故障](../experiments/stage194/ti60/hyperbus/evidence/53313691404/report.json#L308-L320)全部检出：CK# 悬空、DQ0 与 DQ8 互换、两根选通互换、主机抢占选通、读半字颠倒和保留单端设置。DQ 错位在启动帧第三字节就暴露，选通互换直到掩码写第 65 拍才暴露。恢复后通过两次配置和四笔存取。

## 哪些结论还不能外推

本题给定 100 MHz 控制时钟，四拍产生一周期 25 MHz CK。选固定双倍初始延时、一次一个 32 位字。接收端只覆盖所列事务，不模拟完整存储阵列、突发和物理读眼。控制器在预定采样拍检查 RWDS，未实现存储器返回时钟的硬件校准。要落实到芯片，仍要把时钟、双沿输入输出与三态控制映射到具体资源，核对两组数据线的相位、偏斜和 C4 时序角，再验证实际配置位与独立读回。[Efinity 对照](stage-197-efinity.md)按维护者决定跳过。
