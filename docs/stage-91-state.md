# 91　时钟、复位、跨域、存储与时序的实际支持范围

**1.0.1 能表达的状态电路多于隐式单沿仿真能执行的电路。** 有多个有效沿、锁存、异步复位或逐位未知值时，先用 `--events --known-bits`。需要综合同一份源时，还要单独核对目标输出。最明显的边界是 `both` 更新同一个寄存器。

[探针与独立预期](../experiments/stage91/state/cases.py)和[逐项结果](../experiments/stage91/state/results.json)对应提交 `990f9b37`。用[私有发行静态程序](../experiments/patch_release/build.json)与[同源普通和可选 ORC 构建](../experiments/patch_matrix/results.json)核对修订 `1957cad3`、三个二进制的 SHA-256 及版本。静态和普通程序执行的每条对应命令均比较退出码、标准输出和错误输出，结果相同。以下按一份统计。

## 哪些写法可运行

17 组均生成具名 IR，显式解释共 254 个事件。收到输出值同时核对逐位已知掩码。表中隐式栏是 `--sim` 的成功样本数，拒绝均查到 `E_TARGET` 及源码位置。ORC 栏为另建的 LLVM 版本，显式选择引擎并核对实际执行者。

| 电路与目的 | 事件数 | 隐式解释 | 隐式 ORC | 外部回放 |
| --- | ---: | ---: | ---: | --- |
| [上升沿](../examples/clocks/rising.xdl)、[下降沿](../examples/clocks/falling.xdl)，低有效同步复位与保持 | 8 + 8 | 4 + 4 | 4 + 4 | 各四路 |
| [一个寄存器双沿更新](../examples/clocks/both.xdl) | 8 | 拒绝 | 拒绝 | 仅两种行为 RTL |
| [高](../examples/clocks/high.xdl)、[低](../examples/clocks/low.xdl)电平锁存，关门后保持 | 6 + 6 | 拒绝 | 拒绝 | 各四路 |
| [同钟两相独立状态](../examples/clocks/phases.xdl)，无复位 | 5 | 拒绝 | 拒绝 | 四路 |
| [直接异步复位](../experiments/stage6b/fixtures/async_high.xdl)及改用同步释放 | 9 + 9 | 拒绝 | 拒绝 | 各四路 |
| [电平同步](../examples/clocks/level.xdl)，含停钟和采样间脉冲 | 59 | 拒绝 | 拒绝 | 四路 |
| [事件桥](../examples/storage/event.xdl)、[深度 4 异步 FIFO](../examples/storage/async_fifo.xdl) | 25 + 25 | 拒绝 | 拒绝 | 各四路 |
| [深度 3 掩码 RAM](../examples/storage/ram.xdl) 的 `read_old`、`read_new`、`read_now` | 17 × 3 | 3 × 3 | 拒绝 | 各四路 |
| `async_sync` 释放与组合读 RAM，复位撞写沿 | 11 | 拒绝 | 拒绝 | 四路 |
| [带镜像的 ROM](../examples/storage/rom.xdl)、[深度 3 同步 FIFO](../examples/storage/fifo.xdl) | 5 + 19 | 5 + 9 | 拒绝 | 各四路 |

隐式解释在 7 组上通过 31 拍，逐拍检查沿前和沿后值。其余 10 组在首拍前拒绝。选装 ORC 有 2 组通过 8 拍，15 组拒绝。另用上升沿正例确认，静态和普通版选 ORC 提示构建缺少特性，选装版用 ORC 接显式事件也会拒绝。不能把解释执行的结果算入 ORC。

四路指 `--emit v`、`sv`、`rtlil`、`gates`。每份相同输出只[独立回放一次](../experiments/stage91/state/replay.py)。Icarus 12.0 按 Verilog-2005 或 SystemVerilog 2012 解析，两级 RTLIL 先由 Yosys 0.52 读取并转写 Verilog。16 组四路，加双沿的两份 `--sim-rtl`，共 66 份输出、1,000 个事件后观测点与预期一致。没有执行通用综合、器件映射或布线。报告中的 `replayed` 记录各份原始导出摘要。

## 容易混淆的边界

- **沿属于时钟域。** `next` 给出下一状态，`sync rising(clk)`、`sync falling(clk)` 或具名域决定采样时机。单寄存器 `both` 的四种常规输出全部拒绝。若功能确实需要两套独立状态，可用 `TwoPhases`。两相不能直接替换一个双沿状态。电平透明用 `latch` 和 `follow`。外部回放双相时先在输入未知时设定初始时钟，避免 Verilog 把 X→0 当作一次带已知数据的下降沿。
- **释放与传递分开。** 直接异步复位撤销后首个有效沿更新业务状态。`async_sync` 保持两个本地有效沿，第三沿更新。直接读取其他域寄存器得到 `E_CDC`。稳定电平可用 `sync_level`，窄脉冲可能丢失。事件或载荷需握手。本组两钟同时推进，第 4 对沿后可发，第 5 对接收，第 7 对后可见，第 9 对交付。事件桥要等确认返回才可再次发送。深度 3 对异步 FIFO 触发 `E_CHANNEL`，两个域共享直接异步复位触发 `E_RESET`。
- **存储读法决定可见时刻。** 同址先写低半字节、再写高半字节。第二写沿后 `read_old` 得 `xxxx0101`，`read_new` 得 `10100101`。关闭读使能保留读寄存器。组合读 `read_now` 跟随当前地址。深度 3 的地址 3 读零且忽略写。同步复位抑制写入并清读寄存器，原字仍在。缺少 ROM 镜像报 `E_IMAGE`。
- **隐式仿真还要看到沿前值。** 复位后第二拍，读地址 0 的同时向该未初始化字写入 165。组合读在沿后已知，沿前未知导致 `E_UNINITIALIZED`。核过成功首拍和第二拍报错。仅读取已定义地址、显式提供初值，或用显式事件观察未知位，分别适用于不同上电合同。
- **原生 RAM 的端口与复位有限制。** 一个数组重复声明读口或写口、双沿访问、直接异步复位以及 `async_sync` 配寄存读口，五项均在生成 IR 时以 `E_RAM` 拒绝。异步断言同步释放配 `read_now` 可执行。外部测试台按[第 78 阶段的调度实验](stage-78state.md)先驱动原始控制，再在同一时刻用 `#0` 同时更新时钟，避免转写后组合门尚未稳定。

## 时序约束能检查到哪里

[三组成功输出与三条拒绝](../experiments/stage91/state/__main__.py)都另查 `--emit timing`。成功输出的层级均为 `L0`，`sta=not_run`、`clock_relations=unverified`。

| 检查 | 实测 |
| --- | --- |
| [Blink](../examples/timing/Blink.xdl) 的 `@period(20ns)`、模块内 `timing clock` 和[外部文件](../examples/timing/board50.xdlt) | 同为 50 MHz 时保留三个来源。仅改外部为 40 MHz 得 `E_TIMING_CONFLICT` |
| 外部再加同步复位和输出预算 | 复位相对上升沿，−1 ps 至 200 ps，覆盖 26 个寄存器位。LED 相对下降沿，0 至 8 ns。将复位改为相对下降沿得 `E_TIMING_TARGET` |
| 双钟电平同步 | 注释内写约束仍有两个未约束时钟。外部显式提供 20 ns 和 40 ns 后清空未约束时钟列表。给异步断言套用同步复位预算得到 `E_TIMING_TARGET`，要求单独检查恢复和移除 |

## 已有证据与再验证条件

本轮没有发现超出上述合同的执行偏差。[多钟停启与层次](stage-8c.md)、[存储综合前后](stage-8b.md)、[未初始化位优化](ram-defined.md)和[同步复位预算](stage-63.md)沿用各自历史条件。1.0.1 器件数字验证另见 [HX1K 掩码 RAM 与跨域采集](verified-ram.md)和 [HX8K 单钟启动 RAM 整机](verified-system.md)。两项都使用可执行的原始器件模型。不能推及这里全部组合、其他器件、亚稳态或实板。

1. 先在工具层区分“可显式解释、可隐式执行、可综合导出、具备器件证据”。今后若增加目标能力查询，应用本矩阵中的成功和拒绝分别核对，尤其防止双沿行为 RTL 被当成可综合。
2. 多读写或跨钟存储先比较工程侧复制、分银行及仲裁的资源、吞吐和冲突策略。只有独立工程都需要普通组合不能保真的同址行为，才进入[语言候选验证](circuit-validation.md)。须覆盖同时沿、停钟、部分位未知和复位撞写，独立核对物理端口与实际读写。
3. 新增时序检查须提供真实器件路径、未覆盖端点和人为违例。即使两个主钟周期都已填写，也不可据此认定域间关系或恢复移除已检查。

## 从仓库根复测

离线四项测试检查归档与输入、掩码和引擎误报、诊断位置、时钟调度。完整复测使用 Python 3.11+、上述三个 1.0.1 程序、LLVM 21 运行库、Yosys 及 Icarus。

```sh
python3 -m unittest discover -s experiments/stage91/state -t .
source target/p38/env.sh
python3 -m experiments.stage91.state --compare
```

默认路径列在[执行脚本](../experiments/stage91/state/__main__.py)。可用 `--published`、`--default`、`--jit` 分别指定相同摘要的文件。去掉 `--compare` 输出新 JSON 到标准输出，无需覆盖归档。
