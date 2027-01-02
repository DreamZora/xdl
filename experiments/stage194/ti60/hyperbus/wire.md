# X16 三态接收：先查总线归属，再查写回结果

预登记于 2027-01-02 UTC，基线 `310d2fcd`。仅按[开发板原理图第 11 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=11)的 U14 和 [W958D6NW A01-007 第 10～18、23、31、33 页](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=10)检查数字接口。用 [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932) 的 CK# 漏驱动作为接线反例；不借用其他料号的速度级或仿真模型。

## 第一轮：四笔存储请求（91bada67）

[接收端](wire.sv)只看板级封装接口和对外握手，不读取内部状态。时钟为 100 MHz；复位保持 21 拍，外部复位脚释放后再等至少 15,000 拍，不能用 `ready` 抵掉 150 µs 上电等待。以下 n=1 为接收请求的上升沿之后，每四拍一个 CK 周期。

- 在 CK 为低时拉低 CS#。CK# 始终互补。n=2、4、6、8、10、12 六个边沿分别取命令地址，DQ 高字节固定为零。23 位字地址 `71ad35` 选线性存储访问。写命令为 `20 0e 35 a6 00 05`，读命令只把第一个字节换成 `a0`。
- 固定双倍初始等待，命令期间由从端驱动 RWDS=11。写时从端在 n=13 释放，主机 n=61 开始驱动零前导，n=65、67 分别给出高、低半字及高有效字节屏蔽，n=66、68 才采样。读时从端先给 RWDS=00，在 n=66、68 的 CK 边沿分别给出高、低半字和 RWDS=11、00。主机不驱动读数据或读选通。
- 一次只读写一个 32 位字。全写 `deadbeef`，读回，按使能 `1001` 写 `5ac38124` 再读回。两个屏蔽码应先为 `01`、再为 `10`，两次读值依次为 `deadbeef`、`5aadbe24`。检查总线实际写入得到的内容，不能直接返回预期值。n=70 抬起 CS# 同拍完成，n=74 恢复可接收请求。
- 在相同四笔交易上分别注入错线：CK# 悬空应报 `CK# complement`；DQ0 与 DQ8 互换应在第 3 字节报 `CA byte 3`；RWDS0 与 RWDS1 交换报 `RWDS byte mask`；主机提前接管 RWDS 报 `RWDS owner`；读半字倒序报 `read payload`。撤回后四笔均须通过。

## 第一轮复跑

在 Actions 里，对生成的 `pins.vh`、Xumi 导出的 Verilog 及本台架使用 Icarus 12 的 `-g2012 -s tb`，用 `vvp` 运行。正常摘要仅一行 `PASS hyperbus x16 4 transfers`，错稿按上列首差退出。台架不推导真实读眼、相位、时序或上板条件，不代替完整存储器模型。

## 第二轮：从单端默认值实际切换差分模式

2027-01-02 UTC · 起点 `91bada67`。第一轮只查了互补电平，不能证明外设已经选择差分时钟。[W958D6NW A01-007 表 5 和表 11](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/908/W958D6NW-256Mb-HyperRAM-3.0-x16-WLCSP30-datasheet_5F00_A01_2D00_007_5F00_20230314.pdf#page=19)规定上电默认是单端模式，寄存器写在命令地址之后没有存储阵列的初始等待，也没有主机写掩码。本轮保留第一轮四笔存取，额外要求启动帧及以下独立判据：

- 同步复位 21 个上升沿。撤掉复位后的首沿使 RESET# 拉高；自此等待 15,000 个完整周期，即撤销后第 15,001 个上升沿进入启动帧 n=1。其间 CS# 保持高，DQ、RWDS 均须释放；中途送出 `valid` 不能提前发出存储请求，`ready`、`done`、`error` 都不应置位。
- 启动帧 n=2、4、6、8、10、12 从 DQ 低八位依次采样 `60 00 01 00 00 01`，n=14、16 采样 `ff 81`。高字节始终为零，CR1[6] 写零，低两位只读。即使从端在命令期间把 RWDS 拉高，主机也必须立刻续传两个字节且不驱动 RWDS。n=17 释放 DQ，n=18 拉高 CS#，n=22 才接受新请求。启动帧不返回用户完成信号。
- DQ0/DQ8 错位现在应首先报 `CR1 byte 3`。保留其他四个错误的判据，并增加 CR1 末字节误写 `c1`，须报 `CR1 byte 8`。恢复正常接线后只允许一行摘要 `PASS hyperbus differential + 4 transfers`，复跑方式同上。
