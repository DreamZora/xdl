# 第 97 阶段　让一个流跨越不同位宽

三位采样值 5、3、7 连续组成一帧，低位先行。[八拍例子](../experiments/stage97/additions/gear/packetizer.jsonl)先交付 `0xdd`，再交付末尾的 1 位。第二帧的值 2 在第一帧末位交付的同一沿进入，单独交付 3 位，不占用上一帧的填充位。

```sh
g=experiments/stage97/additions/gear
target/release/xumi "$g/packetizer.xum" --library-root "$g/lib" --sim "$g/packetizer.jsonl"
target/release/xumi "$g/serial_loop.xum" --library-root "$g/lib" --emit sv
```

## 怎样选

- 同拍只调整数值位宽，选切片、拼接或[正式数值组件](../stdlib/README.md)，不加寄存器。
- 分多拍保留每个输入位，用试用库 `import trial.streams` 的 [gearbox](../experiments/stage97/additions/gear/lib/trial/gearbox.xum)。[packetizer](../experiments/stage97/additions/gear/packetizer.xum) 的 I 和 O 分别是每拍输入、输出位数。I=1 串转并，O=1 并转串。正整数可例化，已验证参数见组件头。33→1 仅检查提示和编译。
- [serial_loop](../experiments/stage97/additions/gear/serial_loop.xum) 串联两个实例，将每个字按低位先行拆分再重组。发送端与接收端同钟，每位均握手。接不允许停顿的物理串口时应另行保证接收容量和位周期，不可直接用这条链代替采样器。

每笔输入必须恰有 I 个有效位。只有高有效同步复位未断言时，上升沿前的 valid 和 ready 同时为 1 才发生交易。空槽无旁路，输出停顿时稳定，满槽可同沿移出再接受。所有空泡将数据、有效位数和尾标归零。最后一笔输入须标 `last_in=1`。输出 `last_out=1` 时只取低 `count_out` 位，高位补零。未见帧尾的不足 O 位不会自行排空。多次变宽要显式处理短尾，因为下一实例不接受部分有效的输入字。串行链的中间位宽为 1，故不需要额外尾长适配。

复位沿取消在途数据，两端均不计交易，沿后队列为空。初稿把复位直接用于组合屏蔽，触发 `E_RESET`。[修订后的判据](../experiments/stage97/additions/gear/registration.md)保留复位沿前旧引脚，首次复位沿前允许观察未知位。

## 从占用量推导反压

缓存容量为 I+O−1 位，另有占用计数和一位帧尾状态。没有待发帧尾时，本沿交付后若剩余量小于 O，恰可接受下一笔 I 位。已有帧尾时必须同沿交付完才能再接收。首版电路 `698104c8` 先减去本沿交付量再检查余量。现版在未收尾且输出可交付时直接比较当前占用量是否小于 2O。若 I≤O，容量已保证这个条件。写入偏移只在接收时生效，因而只需表示 0 到 O−1。

下表为 Yosys 0.52 的 `synth -flatten -noabc` 结果。Verilog、SystemVerilog 和字级 RTLIL 的计数相同，门级 RTLIL 单列。反压深度只计 `ready_out` 到 `ready_in` 的最长组合链级数，不能当作器件频率。两版触发器数相同。

| I→O | 触发器 | 双 RTL、字级组合单元 | 反压深度 | 门级组合单元 | 门级反压深度 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1→1 | 3 | 18→17 | 4→2 | 18→17 | 4→2 |
| 1→8 | 13 | 103→94 | 4→2 | 118→103 | 7→2 |
| 8→1 | 13 | 65→52 | 9→3 | 68→60 | 7→3 |
| 3→8 | 15 | 119→108 | 4→2 | 133→116 | 7→2 |
| 8→3 | 15 | 124→104 | 8→3 | 132→112 | 7→3 |
| 5→7 | 16 | 133→117 | 8→2 | 139→120 | 7→2 |
| 17→5 | 27 | 244→204 | 11→3 | 245→201 | 7→3 |
| 65→9 | 81 | 835→615 | 13→3 | 829→606 | 8→3 |
| 7→65 | 79 | 629→614 | 12→2 | 620→608 | 8→2 |
| 8→1→8 | 26 | 165→143 | 13→5 | 183→160 | 14→5 |

## 验证和取舍

首版和改进版各跑 9,125 个上升沿。按一版统计，接受 24,799 位，交付 24,500 位，复位取消 299 位。711 次帧尾交付中有 521 次为短尾。所有档位都经历停顿并最终排空。[逐位队列](../experiments/stage97/additions/gear/oracle.py)与[整帧重组](../experiments/stage97/additions/gear/test_gear.py)分别检查位序与帧界。解释器和四种导出综合前后逐引脚检查沿前、沿后，含首次复位前的未知位。采用新反压写法，保留显式试用库。两种调用均为公开验证，未作独立保留工程和配对修改，不进入正式根。

[故障和原始计数](../experiments/stage97/additions/gear/results.json)按每拍两个事件编号。丢帧尾、取错头部位、丢同沿替换、停顿时误移出分别在第 2、6、6、92 拍沿后暴露。串行线接地在第 12 拍沿后将预期的 `0x70` 读成零。首次核对还发现该故障在复位前的额外差异：原始各输出的接收数据为 X，综合后八位均为零。复测直接检查四条路径的网表驱动，确认接收数据已化为常零。该差异单列，复位沿及以后全部故障轨迹均与解释器一致。缺库根、两个零位宽和复位作数据分别在编译时拒绝。

从仓库根复测。整帧核对只需 Python 3.11+。硬件对照另需包含 `698104c8` 的 Git 历史、当前编译器、Yosys 0.52 和 Icarus 12.0。两版使用相同调用者与同一编译器。

```sh
python3 -m unittest experiments.stage97.additions.gear.test_gear
python3 -m experiments.stage97.additions.gear --compiler target/release/xumi
```
