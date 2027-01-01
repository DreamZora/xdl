# 102　两颗 RISC-V 核之间的 DMA 数据核对

## 第 93 阶段登记的任务

**用第二颗核收到的五个字节判断传输是否完成。** [R8](stage-r8.md) 固件原本在 253 字节复制和一次外部中断后发出三个固定字符。新负载在中断返回、完整比较和写成功签名后，再读一遍 64 个目的字并求和，发送一个标志字节和四个数据字节。串行域停钟时四槽异步队列先装满，最后一个字节必须等待。发送端退出、串行线发送、外部接收及另一核读完分别验收。

- 发送端基线为本仓库 `cedfa971` 的 [R8](../experiments/r8/generate.py)、[R7](../experiments/r7/generate.py) 和 [R6c 程序](../experiments/r6c/firmware/copy.S)，按[本仓库权利范围](../RIGHTS.md)使用。两级 RV32I/Zicsr、AXI4-Lite 控制、DMA、1 KiB ROM、1 KiB 共享 RAM、外部中断、GPIO、看门狗和异步串口全部运行。两组配置分别为关闭缓存和两路分离缓存交接。拆成独立用户库，以显式库根组装。修改只在工程和检查器中表达。
- 外部接收器见[固定的 verilog-uart 源码与激励](../experiments/stage102/soc/external/README.md)。独立接收节点使用 [PicoRV32](https://github.com/YosysHQ/picorv32/blob/ef203c2b0a3fb793280f5114941416c425c5b461/picorv32.v) `ef203c2b0a3fb793280f5114941416c425c5b461`（[ISC](https://github.com/YosysHQ/picorv32/blob/ef203c2b0a3fb793280f5114941416c425c5b461/COPYING)，同 [R0](../experiments/rv32/README.md)），无压缩、乘除和中断。通过本地 MMIO 接收五字节并报告。两份外部源码均单独取得、原样编译。开放核运行独立程序，不把机器态中断行为归给 PicoRV32，也不把本仓库的实现作为开源材料分发。
- 系统 25 MHz，串行域 12.5 MHz，每位 24 个串行沿，20 ns 步进 24,000 次。在步号 `[5500,15000)` 内停串行钟，接收侧时钟持续。引脚和发送端整机在同一刺激下分别运行，接收端 RTL 与发送端导出 Verilog 同场连接。初始复位、一次看门狗重启和 GPIO 回环沿用 R8。
- CPU 写回首字后，源字 `i` 为 `0xc0804000 + 0x01010101*i`。DMA 写 63 个整字及尾字的低字节，旧目的字为 `0x3cc3a55a`。故末字应为 `0x3cc3a53f`。总和按模 2³² 为 `0x44fc0de0`，串行顺序固定为 `a5 e0 0d fc 44`。检查逐条退休、握手、写字节、物理数组、IRQ 和返回、满槽轮询、队列交付以及引脚。额外对一次已在请求的 DMA 写施加异步复位，区分已落地部分和取消部分，检查复位后取指。
- 局部修改串口编码，逐字节异或 `0x5a`。外设包改输入名，先保留旧调用者要求定位，再更新控制包。反例还包括发送数据位被改写。撤销后以原配置重跑，并对照源码来源、整机轨迹和交付物。按[规模规则](scale-plan.md)统计实际可达工程，不把外部核、独立监测和多次运行累加成 Xumi 实例。

这是公开的整机验收，参考程序、上游 RTL 和人工预先计算的边界值独立于待测 Xumi。实物板卡及物理时序不在本项结论内。

## 两档均完成发送和接收

[完整复测入口](../experiments/stage102/soc/README.md)和[逐档结果](measurements/stage-102/soc/results.json)。本轮用 Linux x86-64、Python 3.14.4、Clang 21.1.8、LLD 21、Icarus 12 和本地 `target/release/xumi`（版本显示 1.0.1）。交付验收按给定的候选路径另跑。接收节点首次以地址零链接时 LLD 报映像基址为 `0x10000`，已给[该节点](../experiments/stage102/soc/project.py)指定 `--image-base=0 -Ttext=0`，对应 PicoRV32 复位地址。

[检查器](../experiments/stage102/soc/evidence.py)在每个系统上升沿前采样，编号从零开始。两组各有 12,001 份沿前快照，另停钟扫描 256 个 ROM 字和 256 个 RAM 字。每组分别检查 16 次 AR、64 次 R、16 次 AW、64 次 W 和 16 次 B 握手。物理写入按存储器写使能和掩码逐字重建，与独立字节模型和扫描结果三方核对。这里的写入指 Xumi 数字模型的存储数组更新。

| 缓存 | 看门狗重启 | 最后 W / 数组写 / B | IRQ / MRET | TX 忙读次数 | 结果写退休 / 累计退休 |
| --- | ---: | --- | --- | ---: | --- |
| 关闭 | 99 | 556 / 557 / 558 | 565 / 645 | 196 | 7,557 / 1,491 |
| 交接 | 129 | 750 / 751 / 752 | 754 / 891 | 109 | 7,569 / 1,237 |

**F10：完成信号比末字节早约 93 微秒。** 按 20 ns 步号计，`done` 分别在 15,111 与 15,133 拉高。末帧直到 18,853 才开始，外部接收器在 19,781 完成第五笔握手。接收器共受阻 10 拍，逐帧检查起始、数据、停止位及停顿期间的稳定性。[接收程序](../experiments/stage102/soc/node.S)在 [MMIO 适配器](../experiments/stage102/soc/monitor.v)上恰读五次，按小端拼回四字节，写 `0x1004 = 0x44fc0de0` 和 `0x1008 = 1`。带探针的 Xumi 解释执行和不带探针的 Verilog 导出均按独立预期检查引脚，另核对两边所有 GPIO、重启、结果和起始位时刻。

**F43：在途复位可取消已握手的写。** 独立重启用例在第七次 W 握手后、对应存储沿到来时断言复位。两档在复位中完整扫描 64 个目的字，前六字已复制，第七字起仍是保护值。关闭缓存在步号 607 断言、618 观察到重新从复位地址退休，交接档为 995 和 1,028。这个中断试验止于重新退休，区别于上表看门狗重启后跑完的成功路径。

## 修改和规模

两档分别做了[四次工程变化](../experiments/stage102/soc/edits.py)。只改 `uart_tx.xum` 时线上的数据变为 `ff ba 57 a6 1e`，CPU 仍提交原字节。把 `board_io` 的 `tx_ready` 改为 `tx_space` 后，未升级调用方在 `dma_control.xum:62:50` 报 `E_PORT`，指向 `station.machine.control.peripheral`。调整调用处共改动两份文件，运行恢复。再反转载荷最低位，正常编译但第 4,266 / 5,800 个沿前样本已发现 165 变成 164。映射分别落在调试 Verilog 的第 1,438 / 1,676 行，源头均为 `board_io.xum:56`。全部撤回后，来源图、双 RTL 映射、Verilog 文本和调试轨迹逐项恢复。

| 交付工程 | Xumi 文件 / 行 | 子实例 / 独立特化含根 | IR 节点 / 信号 | IR 寄存器位 |
| --- | --- | --- | --- | ---: |
| 关闭 | 22 / 1,765 | 17 / 18 | 5,053 / 1,370 | 2,349 |
| 交接 | 24 / 1,963 | 22 / 20 | 6,103 / 1,597 | 3,184 |

按实际可达的非调试工程统计，含四份索引，四个独立库根为 `soc.processor`、`soc.fabric`、`soc.devices`、`soc.link` 各供一个库。最大深度为三层子实例。两域共 8,224 位 RAM（含四槽队列）、8,192 位 ROM，另列 IR 中角色为 `register` 的状态，不折算为器件触发器。Xumi 行数包含从原工程生成的代码；新增维护入口为[工程组装](../experiments/stage102/soc/project.py)、[校验和循环](../experiments/stage102/soc/report.S)、接收固件和 MMIO 适配器。最大通过配置是完整缓存交接档，外部 RTL 另有两个依赖。此处未做多核共享缓存或更大阵列的容量推断。

## F22：停钟、半帧和写入重启的历史回归

另用[原固件及六组边界](stage-17-reset.md)复查两种复位的区别。向[旧记录](../experiments/reset_review/results.json)执行 `--compare` 首次失败在 `exports`。逐行对照历史程序输出，只有两档 SV 变化：关闭缓存改 6 行、交接改 11 行，均为 [F64](language-feedback.md#f64-子模块实参在-systemverilog-中失去位宽上下文) 增加的子模块实参定宽转换（`8896eae0`）。例如 `(pair & full)` 变成 `1'(pair & full)`。其余六份输出不变。

[当前程序重建回放](measurements/stage-102/soc/reset.json)核对了 28,627 个解释事件、两次故障和四种输出综合前后共 48 条轨迹（229,016 个硬件事件）。工程、行为、注错和硬件对照结果均与旧记录一致。暖重启后保留已交接的串口字节，外部复位清队列并取消半帧。三组写前缀为 40、36、32 字节。正常测试先稳定复位再送时钟。另将两钟和复位合在一次阻塞赋值的调度反例仍有六条路径在事件 738 多写，提前一个事件断言均吻合。不要用存在调度竞争的写法判定存储语义。

```sh
python3 -m experiments.reset_review --compiler target/release/xumi --quick \
    --compare docs/measurements/stage-102/soc/reset.json
python3 -m experiments.reset_review --compiler target/release/xumi --jobs 2 \
    --save target/reset-102.json
```

短测核对工程、轨迹、故障与八份输出。完整复测另需 Yosys 和 Icarus；输出再次变化时，对不同的产物重新核对行为。

## 第 103 阶段复验

候选包 `candidate.json` 标注修订 `7348fd8b`。直接运行包中的 Linux x86-64 静态 `xumi`，关闭缓存与缓存交接两档的结果文件和[第 102 阶段记录](measurements/stage-102/soc/results.json)逐字节一致。两档均重建并运行两份固件，完成 253 字节 DMA、在途复位、完整存储扫描和外部 Verilog 联调。PicoRV32 各读到五字节，均写回 `0x44fc0de0` 和成功码 1。局部改动、跨包改名、首次故障位置与回退结果也一致。

F22 短测的六组工程轨迹、两项注错及八份输出均匹配[重建记录](measurements/stage-102/soc/reset.json)。四种格式的综合前后检查沿用相同输出的 48 条回放。用[已准备的上游检出](../experiments/stage102/soc/README.md)在仓库根复验：

```sh
set -e
compiler=target/stage103/final/kit/xdl
python3 -m experiments.stage102.soc --compiler "$compiler" \
    --uart .worktrees/upstream/verilog-uart-1b867e53 --pico .worktrees/upstream/picorv32-ef203c2b \
    > target/stage103/soc.json
diff -u docs/measurements/stage-102/soc/results.json target/stage103/soc.json
python3 -m experiments.reset_review --compiler "$compiler" --quick \
    --compare docs/measurements/stage-102/soc/reset.json
```
