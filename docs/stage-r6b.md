# R6b　RV32 两级流水核

**R6c 选用 [PipeCore32](../examples/rv32/PipeCore32.xum) 和原 AXI4-Lite 控制通路，保留 [IrqCore32](../examples/rv32/IrqCore32.xum) 做对照。** 六组整机在各自相同的主干和固件下，每拍提交数提高 20.3%～38.1%。代价是更多 ROM 访问和更长的组合路径。五份本地固件在每笔应答额外等待 22 拍时已经出现负收益。DMA 争用时需要重新测量。

## R6b.1　如何认定一条指令真的执行了

[验收约定](../experiments/r6b/contract.md)与[十字程序](../experiments/r6b/baseline/README.md)先于新核提交。三种事件分别计数。设备在接受时读清或写入，主机在收到应答时获得数据或错误，指令在退休时更新架构状态。手排反例检查受阻撤回、迟到交付和同 PC 重取。即使没有退休，错误路径触碰设备也判失败。

多周期核用 53 拍完成含分支、跳转、读清、依赖和发送的 8 条指令。独立负载中断程序在第 37 拍先退休加载，第 38 拍再保存下一 PC。两份程序经解释器和显式 ORC 重放。原核没有错路取指，冲刷由新核另验。

## R6b.2　取指与执行怎样重叠

[新核](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/PipeCore32.xdl#L127-L165)沿用原端口、译码、立即数、寄存器堆、运算、字节选通和 CSR。取指级在执行级退休普通计算或跳转时提出 PC+4。前一条的写回到下一条读寄存器前已经可见。加载先等应答再写回。CSR、MRET、FENCE、访存和异常不提前取指。没有旁路网络，端口至多一笔在途。

只有当前与顺序地址同在 1 KiB 无副作用 ROM 时才能预取。实际下一地址不同，或紧邻的中断边界采纳中断，就作废该请求。已给出的地址仍须保持到接受，迟到的字和错误都要排空。端点失联会阻塞后续取指，包括中断向量。正常取指的执行权限由平台保证。复位由端点和核共同执行，沿前的旧电平不算交付。

- [七组手排时序](../experiments/r6b/local/README.md)共 321 拍，62 次退休，32 次同沿接受取指，排空 13 次，其中 3 次返回错误。十字程序采用相同的数据等待，53 拍降到 35 拍，错路 LW、SW 所在的两个字都读回，但只发生一次读清和一次发送。11 处源码变异在双引擎与四路输出综合前后均命中预定首差。
- [五份固件](../experiments/r6b/isa/README.md)复核 R3 的 38 种指令、451 次退休和 84 笔数据传输，另查 26 个停止点。每档重放新旧核的解释器及 ORC。沿用 R3 已审阅的外部参考，本轮未重跑 Sail、PicoRV32。长程序的五档结果不计复位与异常测试。

| 额外等待，接受 / 应答 | 多周期拍数 | 两级拍数 | 节省拍数 |
| --- | ---: | ---: | ---: |
| 0 / 0 | 2,423 | 1,261 | 1,162 |
| 2 / 3 | 5,098 | 4,201 | 897 |
| 0 / 21 | 13,658 | 13,609 | 49 |
| 0 / 22 | 14,193 | 14,197 | −4 |
| 0 / 32 | 19,543 | 20,077 | −534 |

每档有 366 次预取，53 次作废。第二档在全部错路应答中注入错误，未引发额外陷入。每笔固定多等 `d` 拍时，这组程序节省 `1162 - 53*d` 拍。该关系依赖控制流和单笔在途，不能把 22 拍作为其他程序、共享总线或不同存储的通用阈值。

## R6b.3　精确异常和中断

[24 组手排程序](../experiments/r6b/traps/README.md)共 700 拍，205 次退休、11 次同步异常、10 次中断、7 处额外复位。手排预期另与[独立模型](../experiments/r6b/model.py)逐拍对照。解释器、ORC、四路输出综合前后全部通过。另在双引擎检出 9 处源码变异。

- 第 16 拍，外部、软件、定时器中断与预取错误同时到达。保存 `mepc=0x80000014`、`mcause=0x8000000b` 和零 `mtval`，旧错误不能转为取指异常。随后在 MRET 恢复使能后重新判定。
- 第 53 拍，已跳转但旧地址尚未接受，软件中断须保存实际目标 `0x80000018`。第 87 拍先写回加载结果，第 88 拍进入中断，返回后的半字写仅提交一次。
- [综合归因](../experiments/r6b/traps/README.md#额外四个触发器的来源)追到单核 `phase` 的 3 位二进制与 7 位独热编码。其余 1,319 位逐位一致。关闭 FSM 优化后四路均为 1,322 个触发器。原流程、关闭优化和拆分同步复位共 10 份映射网表都通过同一段 700 拍重放。

## R6b.4　原生整机

[生成与审计](../experiments/r6b/README.md)复用 R5 的两块原生存储、外设、桥、程序和激励规则。每轮实际重建固件，解释器交互重放，按实际外设交付安排 GPIO 和 UART。单独核对时钟、图、镜像、沿前与沿后引脚、地址与响应、APB、副作用及 IRQ。每次执行后再用 256 拍复位扫描完整 ROM 与 RAM。显式 ORC 在六个含存储工程均按预期返回 `E_TARGET`。

表中每格依次为轮询 / 中断固件。拍数含启动复位，不含扫描。物理事件包括所有主机完成、实际 RAM 写、APB 访问、提交和中断。有效事件只扣除有完整来源和应答的作废取指。

| 主干 | R5 拍数 | R6b 拍数 | 重叠 | 作废 | 物理事件 | 有效事件 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AXI4-Lite | 1,702 / 1,761 | 1,415 / 1,406 | 117 / 107 | 25 / 14 | 411 / 417 | 386 / 403 |
| AHB-Lite 寄存 | 1,509 / 1,562 | 1,197 / 1,193 | 117 / 107 | 25 / 14 | 411 / 417 | 386 / 403 |
| AHB-Lite 直通 | 1,351 / 1,398 | 1,011 / 1,012 | 120 / 110 | 27 / 16 | 423 / 429 | 396 / 413 |

[六组实测](../experiments/r6b/results.json)均与各自的 R5 基线逐事件对齐。共 986 次退休，1,107 次真实取指，678 次提交与取指接受重叠。每组发出 `0x41`、收到 `0x5a`、写 RAM 12 次。中断版入口原因依次为 11、11、11、3、7，轮询版无中断入口。

**直通版多一次轮询。** AXI 和寄存 AHB 分别在第 274、242 拍沿后收到 UART 字节，第 285、243 拍读到 PENDING 为 3。直通在第 202 拍先读到 2，第 211 拍才就绪，第 234 拍重读为 3。与 AXI 的首差为物理事件 80、有效事件 78。额外一轮包括 4 次退休、1 次 APB 和 5 次有效主机完成，另有 2 次错路取指。[比较器](../experiments/r6b/__main__.py)保留这 12 项，再对齐后缀，严格比较结论仍为不同。

### 硬件和编辑成本

[硬件验收](../experiments/r6b/hardware/README.md)覆盖 Verilog、SystemVerilog、字级 RTLIL 和直接门级。24 份输出在综合前后共重放 57,872 个执行拍、12,288 个扫描拍。与对应 R5 整机相比，少 31～32 个触发器，多 248～269 个组合门。双 RTL 与字级 RTLIL 最长路径增加 7 级，直接门级增加 2 级。测量采用通用单元，未测器件映射、STA、布线频率或仿真器墙钟加速。

[常驻换核和恢复](../experiments/r6b/edits/README.md)覆盖 AXI 与寄存 AHB，两份固件共 56 对冷暖请求。CPU 实例路径保持不变，换核及切回均重建 5 个定义，分别复用 25、24 个。36 次旧映射或旧 RTL 交付均被拒绝。未计编辑耗时。

**整机覆盖缺口。** 取消跳转冲刷会在 AXI 第 254 拍或 AHB 第 217 拍提前退休。删掉中断同沿取消条件却通过四组换核回归。六组整机的 121 次作废均来自重定向。把相同变异交给定向中断试验，第 16 拍沿后 `req_valid` 应为 1 却为 0。因此保留本地碰撞、双总线事件与硬件验证三组判据。[反馈清单](language-feedback.md#r6b-的复核结果)记录工具和验证库的后续任务。

## 从仓库根复测

离线单测需 Python 3.10+ 标准库。完整复测另需 Linux、Clang、LLVM 工具及 `ld.lld-21`、Icarus、Yosys、GNU time，以及 [ORC 构建环境](../experiments/stage7d/README.md#7d3-进程内-orc)。只看一个可运行工程可用[独立导出命令](../experiments/r6b/README.md)。

```sh
python3 -m unittest discover -s experiments/r6b -t .
cargo build --locked --release --bin xumi
cargo build --locked --release --bin xumi --features llvm-orc --target-dir target/8b-orc
jit=target/8b-orc/release/xumi
python3 -m experiments.r6b.baseline --orc "$jit"
python3 -m experiments.r6b.local --orc "$jit" --jobs 3
python3 -m experiments.r6b.isa --orc "$jit"
python3 -m experiments.r6b.traps --orc "$jit"
python3 -m experiments.r6b.traps.phase
python3 -m experiments.r6b --orc "$jit" --json target/r6b.json
python3 -m experiments.r6b.hardware --jobs 4 --json target/r6b-hw.json
python3 -m experiments.r6b.hardware --check target/r6b-hw.json --compiler target/release/xumi
python3 -m experiments.r6b.edits --json target/r6b-edits.json
```
