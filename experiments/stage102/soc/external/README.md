# 外部 RTL 接收五字节报告

把整机输出的 Verilog 模块 `station` 直接接到独立的 [verilog-uart 接收器](https://github.com/alexforencich/verilog-uart/blob/1b867e53af738e4a8bc7c839ca2f1c07f40382dc/rtl/uart_rx.v)。源文件与 [COPYING](https://github.com/alexforencich/verilog-uart/blob/1b867e53af738e4a8bc7c839ca2f1c07f40382dc/COPYING) 都采用 MIT 许可，版权归 Alex Forencich。此处仅用固定修订作外部对照，源码单独取得，保留原版权和许可。上游已[停止维护](https://github.com/alexforencich/verilog-uart/tree/1b867e53af738e4a8bc7c839ca2f1c07f40382dc)。

在主工作树根准备一次检出，与[双核联调](../README.md)共用，后续可离线复测。需要 Git、Icarus Verilog 和 vvp。

```sh
set -e
git clone https://github.com/alexforencich/verilog-uart.git .worktrees/upstream/verilog-uart-1b867e53
git -C .worktrees/upstream/verilog-uart-1b867e53 checkout --detach 1b867e53af738e4a8bc7c839ca2f1c07f40382dc
```

## 预登记

- 接收器只观察串行线。8N1，数据宽 8，最低位先发。每位 24 个串行时钟，接收器 `prescale=3`，使用独立、连续运行的 12.5 MHz 时钟。接收器同步复位至少一拍。
- 沿用 [R8 外部观测](../../../r8/hardware/pins.py) 的复位和 GPIO 回环下拉。系统时钟 25 MHz，复位观测后每 20 ns 记录一行，共 24,000 步。发送时钟在第 5,500 至 14,999 步强制为低，第 15,000 步恢复。恢复前串口应保持空闲。
- 看门狗恰好一次单拍重启，此后 GPIO 驱高再释放，`done` 恰好拉高一次，`fault` 不得出现。每个引脚的变化都须落在所属有效沿。
- 在接收器 AXI Stream 输出端，每个字节先连续两拍拒收，期间数据与有效位必须保持。只统计有效且就绪的上升沿，逐字节对照独立固件预期，要求恰好五笔。另按线电平逐位核对起始、数据、停止和空闲。拒绝丢帧、额外串口活动、未知值、帧错、溢出和未排空。
- 本项只检验混合 RTL 数字互操作，不从外部接收计数反推内部总线完成、中断或存储副作用。

## 独立入口

`replay(work, design, expected, source)` 接受绝对路径的临时目录、`station` 顶层的 Verilog 文件、五字节的独立预期和上述检出目录。函数先用 Verilog-2001 模式单独解析设计，再接[测试台](bench.v)。`starts` 是线上的起始位，`transfers` 是接收端实际握手，两者都按复位观测为 0 的 20 ns 步号记录。

整机加 `monitor=(monitor_v, pico_v)` 可将接收端真实交付同时送给外部 CPU。测试台只传出 `NODE ` 开头的原始监测行，交由整机另验。
