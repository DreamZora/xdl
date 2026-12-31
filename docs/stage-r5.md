# R5　用同一个 MCU 更换总线

**保留 AHB-Lite 寄存返回作为跨总线对照，另保留响应直通作为时间敏感反例。** 同一多周期核、同一份固件，寄存版每笔少一拍，两个程序的 789 个有序事件逐项一致。直通版提前读到尚未就绪的外设，多跑一次轮询。只检查退出码和 RAM 会漏掉这次差异。

## R5.2　独立主机和目标

[验收边界](../experiments/r5/contract.md)依据 [Arm IHI 0033B.b](https://documentation-service.arm.com/static/5f91607cf86e16515cdc3b4b?token=#page=53) 选取单主、32 位小端、SINGLE、IDLE 和 NONSEQ。工程采用高有效同步复位。在非复位沿，HREADY 为高时接受地址，写数据和完成响应属于之前接受的请求。等待时不得推进，错误响应分两拍。复位沿前检查旧信号，沿后检查空闲状态。

| 对照 | 正常激励 | 源码故障和首差举例 |
| --- | --- | --- |
| [阻塞式主机](../experiments/r5/bridge/README.md) | 6,305 拍，3,092 个本地请求，含 3,072 个偏移、宽度、选通、方向和取指组合。8 次复位取消，44 笔总线完成 | 14 项均检出。等待时提前响应在第 6 拍，放行中断领取字的窄读在第 33 拍 |
| [独立双目标](../experiments/r5/targets/README.md) | 211 拍，116 次地址接受、113 笔完成、3 笔取消。91 次完成与新地址重叠，其中 70 次跨目标 | 7 项均检出。按新地址送旧响应在第 5 拍，错误后仍写入在第 14 拍 |
| [整机三窗口解码器](../experiments/r5/router/README.md) | 寄存 500 拍、直通 442 拍。每版 138 笔、36 次重叠，另查跨界、独立写通道背压和旁路伪响应 | 每版 16 项均检出。等待期错误推进在第 3 拍让 ROM 的读写通道同时有效 |

前两组用独立向量分别查解释器、显式 ORC 以及四种输出综合前后。主机实现见 `0cb51fb`，双目标见 `0dafd8e`，`2d34ee6` 将两个目标分配给独立的 1 KiB 对齐窗口并重跑。第三组属于 R5.3，使用解释器直接驱动叶端。整机固件没有产生全部窄访问和错误，故三组分别计数。

## R5.3　整机与时间敏感反例

[原对照](../experiments/r5/README.md)的第二主端口保持空闲。`1970a30` 提取共用的本地接口、叶端接线和 APB 外设板生成器，保持原工程字节不变。`fc1472b` 将主干替换为 [AhbBridge](../examples/ahb/AhbBridge.xum) 和 [AhbFabric](../examples/ahb/AhbFabric.xum.in)。地址译码、等待、写数据相位和错误响应由 AHB 主干处理，移除原仲裁及两个主入口缓冲。原生 BootRom、ScratchRam 和 AxiApb 的叶端仍用原读写通道。核、两块 1 KiB 存储、十个 APB 端点、设备地址头文件、镜像及中断线路不变。

[交互重放](../experiments/r5/paired.py)逐拍从 Rust 解释器读回实际输出，再按本次 APB 交付安排 GPIO 和 RX。另用[独立模型](../experiments/r5/model.py)逐拍对照全部引脚。片上定时器按本地时钟递增，独立检查比较值、MTIP、MSIP、MEIP、领取及完成。用[传输解码器](../experiments/r5/decoder.md)分别恢复主机取数和存储实际写入，再用[提交检查器](../experiments/r5/retirement.py)从程序字节和寄存器值核对取指、分支、写回与访存。仅覆盖两份固件所用指令。最终复位扫描 256 拍，每拍同时比较 ROM 和 RAM 的沿前与沿后值，另查空闲总线及保护区。

| 配置 | 执行拍，轮询 / 中断 | 主机完成 | 提交 | 有序事件 | 每份固件的 PENDING 读值，含服务后检查 |
| --- | ---: | ---: | ---: | ---: | --- |
| 原 AXI4-Lite | 1,702 / 1,761 | 193 / 199 | 160 / 166 | 386 / 403 | 2、3、0 |
| AHB 寄存 | 1,509 / 1,562 | 193 / 199 | 160 / 166 | 386 / 403 | 2、3、0 |
| AHB 直通 | 1,351 / 1,398 | 198 / 204 | 164 / 170 | 396 / 413 | 2、2、3、0 |

[原始记录](../experiments/r5/paired.json)包含事件摘要、局部时钟窗口与首差。六次执行均写日志与退出字共 12 次，发出 `0x41`，收到 `0x5a`。各中断版均进入五次处理程序，轮询版无中断入口。两份程序各自的三版终态一致。

**为什么快一拍反而多执行四条指令？** 两份程序在这段路径相同。发送寄存器的 APB 写入后第 17 拍开始接收帧，第 57 拍沿后就绪。三版写入分别在 286、254、223 拍，就绪分别在 343、311、280 拍。第二次 PENDING 读发生在 358、318、279 拍。直通在就绪前读到 2，其余两版读到 3。

- 第一处差异是事件 78，外设页 `0x1074` 的读取。事件 82，`0x80000070` 的分支在原路径继续到 `0x80000074`，直通跳到 `0x8000007c`。直通在第 314 拍再次读取，才得到 3。
- 严格比较判为不同。原事件 78 与直通事件 88 开始的后续序列逐项一致。中间的 10 个事件全部归档，含四次提交、五笔主机完成和一次 APB 读取。回归还会破坏差异前后事件、扫描期信号和终态，防止预期分支掩盖其他错误。
- 按寄存返回主对照，执行拍数合计由 3,463 降为 3,071，减少 392 拍，约 11.3%。这是两个固定工程的时钟周期差。未测仿真加速比或设备运行频率。

## R5.4　切回与成本

[同一常驻会话](../experiments/r5/edits/README.md)往返切换两份固件，每次和干净构建对照。19 对请求一致，34 个旧文件、旧映射或错误位置均被拒绝。切入 AHB 更新 6 个定义，切回 AXI 更新 7 个，各复用 23 个。单换固件更新 BootRom 和 NativeMcu。还原源码、输入、镜像、IR、映射、双 RTL 和完整轨迹后，原文件再次通过校验。接线与异常定位结果回写[五项反馈](language-feedback.md#r5-的复核结果)。

[硬件验收](../experiments/r5/hardware/README.md)覆盖三种配置、两份固件和四个独立出口。SystemVerilog、Verilog-2001、字级 RTLIL 和门级 RTLIL 各查综合前后。共 24 份输出、48 次回放，74,264 拍固件和 12,288 拍扫描。原总线的八份输出和综合结果与 8b.4 归档一致。

以轮询程序的 Verilog-2001 为例，原总线、寄存返回、直通分别有 10,609、10,348、10,315 个触发器，最长组合路径为 74、76、76 级。原总线含第二主机接口和仲裁，观测点也不同。各路径的通用门数和逻辑级数仅用于跟踪工程变化。未做器件映射或 STA。

首次直通设计在 Yosys `synth -flatten -noabc` 后仍有 32 位应答数据状态。`03e44ca` 通过触发器输出位确认残留，`5d774c1` 改为生成时静态选择是否保存。对照同一批输入，四个出口都比旧直通版减少 32 个触发器和 4 个组合门。与寄存版比，直通版减少 33 个触发器，增加 28 个组合门。最长路径仍从 CPU 的 `size` 到桥控制，级数没有缩短。

## 从仓库根复测

使用 Python 3.10+，默认 release 无需 LLVM。完整固件重建另需 Clang、LLD 和 LLVM 二进制工具。显式 ORC 使用 [LLVM 21 构建](stage-7d3.md)，含存储的整机应收到 `E_TARGET`。硬件回放另需 Linux、GNU time、Icarus 和 Yosys。

```sh
cargo build --release --locked --bin xumi
python3 -m unittest discover -s experiments/r5 -t .
python3 -m experiments.r5.bridge --quick
python3 -m experiments.r5.targets --quick
python3 -m experiments.r5.router
python3 -m experiments.r5.paired --quick
python3 -m experiments.r5.edits --json target/r5-edits.json
python3 -m experiments.r5.hardware --check --compiler target/release/xumi
```

[主机](../experiments/r5/bridge/README.md#复测)和[双目标](../experiments/r5/targets/README.md#复测)全量另跑 ORC、综合和注错。整机完整执行如下。`--check` 只复核归档和可选导出，重新综合使用最后一行。

```sh
cargo build --release --locked --bin xumi --features llvm-orc --target-dir target/8b-orc
python3 -m experiments.r5.paired --orc target/8b-orc/release/xumi --json target/r5-paired.json
python3 -m experiments.r5.hardware --jobs 4 --json target/r5-hw.json
```

要查看生成的完整 Xumi 工程，执行 `python3 -m experiments.r5.system irq target/r5-irq`，指定一个空目录。命令会打印进入该目录和重放向量的命令，需将 `target/release` 的绝对路径加入 PATH。换用 `poll` 可看轮询程序，加 `--fast` 选择直通。无需改编译器或语言语义。
