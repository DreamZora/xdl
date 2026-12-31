# 第 10 阶段工程路径验收

## 预登记

以 [10a](stage-10.md) 的 IHP SG13G2 标准单元、Yosys 和 OpenSTA 为基础。采用 Xumi 字级 RTLIL 直出，冻结输入、映射文件与工具版本，固定典型角和 10 ns 主钟。选取以下实际设计，按实例和信号位预定路径，禁止根据剩余裕量删除失败项。

| 对象 | 范围 | 要求 |
| --- | --- | --- |
| [Pe](../examples/tiny_tpu/Pe.xum) | 原尺寸单个 PE，包括 Mul8 子实例 | 权重寄存器最低位和符号位发射，经乘法与累加，至结果高位寄存器。检查乘法及加法的实际逻辑实现 |
| [TileQueue](../examples/conv/TileQueue.xum) | 全部八个 2×32 位银行 | 逐银行、逐槽查低位与高位，从输入经写端口到存储位，再经读端口到对应输出位。独立推导 A 转置与 B 直通的位号 |
| [NativeMcu](../experiments/stage8b/system/) | 8b.4 的 R6a.2 中断工程，含实际固件及两个 256×32 存储体 | 保留核、桥、互连及存储，按寄存边界分段检查 CPU 请求至 RAM、RAM 读回。确认初始化镜像和端口形状，区分 ROM 常量与 RAM 状态 |

逐项查原始单元、映射后资源和真实引脚连通性，核对 OpenSTA 识别的时钟和最小、最大路径。端点必须回到 Xumi 实例、位和源行。故意切断预期路径、错配旧网表与新约束，两者都必须被拒绝。无路径、工具限制和违例分别记账，禁止用进程成功或正裕量代替覆盖检查。

本项属于 L2 路径抽查。PE 和队列保留模块全宽，但与整机集成分开计。未布线，无专用 SRAM 或 DSP 模型，不对 ASIC 上电内容、异步复位、全部 I/O、跨角签核或可达频率作推断。若容量不足须说明实际规模与缺项。

## 实测

**172 项预定检查全部取得报告，其中一项违反 10 ns 建立时间要求。** 使用 SG13G2 典型角 `typ_1p20V_25C`，理想时钟，未提取布线寄生。表中的每个数都是抽查范围内的最差裕量，单位 ns。每对源终点都查最小和最大各一次。

| 设计 | 对数 | 寄存器 | 其中 RAM 位 | 组合单元 | 最小裕量 | 最大裕量 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Pe](../experiments/stage10/paths/evidence/Pe/slack.tsv) | 4 | 48 | 0 | 535 | +1.119209 | +2.099477 |
| [TileQueue](../experiments/stage10/paths/evidence/TileQueue/slack.tsv) | 64 | 527 | 512 | 1,643 | +0.279623 | +8.765449 |
| [NativeMcu](../experiments/stage10/paths/evidence/NativeMcu/slack.tsv) | 18 | 10,602 | 8,192 | 37,596 | +0.373815 | **−1.564965** |

[原始单元与映射清单](../experiments/stage10/paths/evidence/report.json)记录各工程的来源、工具、网表、SDC、日志摘要和逐种单元计数。SG13G2 标准单元库中本次使用的时序单元只有 `sg13g2_dfrbpq_1`，其余硬件为普通组合逻辑。没有专用 DSP 或存储宏。逐位匹配 Q 线网与展开后的状态名，检查每个 RAM 位对应唯一寄存器，按实例及 Xumi `netmap` 恢复声明和读写行号。OpenSTA 的全体寄存器及主钟上升沿寄存器集合均与映射文件一致。

### CPU 到 RAM 数据链路

未缩小 R6a.2 的 `irq` 工程。用 [8b.4 生成器](../experiments/stage8b/system/__init__.py)核对工程源文件和固件清单。字级 RTLIL 中 BootRom 为 1 读 0 写，ScratchRam 为 1 读 1 写，两个 INIT 均按地址逐字核对。映射后 ROM 为常量解码，RAM 的每个位都落到寄存器。Liberty 触发器没有按镜像上电的保证，本项只检查映射前初值和映射后的时序，初始化行为另见 8b.4 功能验证。

按位 0 和 31 各追踪七段传输。两端地址分别为 [ScratchRam](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/storage/mcu/ScratchRam.xdl#L19) 的第 0 与第 255 字，写入和读出分开查，共享的五段只计一次。各段以寄存器为界，不能把各自的最大延迟相加当作单周期路径。

```text
IrqCore32.rhs → AxiBridge.payload → AxiInbox.write_data → Fabric.word
             → ScratchRam.cells[0 或 255] → ScratchRam.value
             → Fabric.value → IrqCore32.result
```

[违例报告](../experiments/stage10/paths/evidence/NativeMcu/max.txt)从 `g82733/Q` 到 `g82643/D`，对应 [CPU 操作数 rhs 的第 0 位](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/rv32/IrqCore32.xdl#L32) 至 [AXI 桥 payload 的第 0 位](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/axi_lite/AxiBridge.xdl#L55)。数据到达 11.428210 ns，要求在 9.863246 ns 前到达。该路径位于请求进入桥的第一段。该段是否能在特定指令下激活还需独立判定，没有添加例外。[每个端点](../experiments/stage10/paths/evidence/NativeMcu/endpoints.json)保留完整实例名，能区分多个同型接收器。未逐位验余下数据、地址、掩码、握手和外设，也未分析整套固件的动态路径。

### PE 和缓冲

- [Pe](../experiments/stage10/paths/evidence/Pe/endpoints.json) 取 `weight[0,7]` 到 `result[15,31]` 的四个组合。[Mul8](../examples/mac/Mul8.xum) 在字级已经展开成部分积及加减法，其中有 13 个加法单元。父层另有 [32 位累加](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/tiny_tpu/Pe.xdl#L22)。综合时只保留普通逻辑和寄存器。未检查整个阵列的级联、布线与广播。
- [TileQueue](../experiments/stage10/paths/evidence/TileQueue/endpoints.json) 逐银行、逐槽取第 0 和 31 位。每个存储位各查输入至 D、Q 至输出两条路径。A 将输入的字节号放到行号，银行号放到行内字节号，B 直接按银行拼接。八个字级存储均保留异步读、同步写各一端口。只查原队列，未连同卷积整机一起映射。
- [队列预算](../experiments/stage10/paths/evidence/TileQueue/base.xdlt)覆盖两个输入总线与两个输出总线的 320 位，输入转换时间 0.1 ns，输出负载 0.05 pF。这里只抽查上表的源终点对。Pe、TileQueue、NativeMcu 分别保留 8、11、158 个无预算 I/O 端口名，详见记录中的 `unconstrained_io`。未做复位释放检查或全设计收敛判定。

### 漏项和过期

三份设计都保留原始字级网表、映射及文件名，单独把 Xumi 约束周期改为 9 ns，再令 Rust 验证原 `netmap` 与 RTLIL。三份都因 `timing_files` 内容变化触发 [E_STALE_MAP](../experiments/stage10/paths/evidence/NativeMcu/stale.log)。重新生成合法约束后沿用同一映射的对照见 10a。报告另绑定输入、映射、端点和约束摘要。

分别对三个工程误切一对路径，均恰好漏掉两项 min/max。NativeMcu 切掉上述违例后仅剩的 34 项全部满足，进程成功退出，覆盖检查仍检出缺口。队列再独立漏掉 `a_tile[0]` 的两条输出延迟，两个槽各漏两项，只有 124/128。所有故障下未受影响的路径裕量保持不变。

## 复测

使用 [10a 相同工具和三个已锁定库文件](stage-10.md#从仓库根复测)。本扩展核实三个库文件摘要，只用典型角映射和分析。需要 Python 3.11+、Yosys 及同版 ABC、OpenSTA 2.0.17 和 Rust 编译器产物。

```sh
cargo build --locked --release
python3 -m unittest discover -s experiments/stage10/paths -t .
python3 -m experiments.stage10.paths --compiler target/release/xumi --libs "$libs" --compare
```

[入口](../experiments/stage10/paths/__main__.py)在 `target/stage10/paths/run-*/` 下按工程分别保存 Xumi 快照、`design.rtlil`、`design.netmap`、`raw.json`、`cells.json`、`mapped.v` 和每次分析用的 SDC、Tcl、完整报告。每项工程的 `external_seconds.json` 单列 Yosys（含 ABC）和各次 OpenSTA 进程的墙钟耗时，排除 Python 检查和 Xumi 编译。耗时受机器负载影响，不参与复现比较。仓库只存摘要、端点、逐对结果、最差路径原文和过期错误。去掉 `--compare` 可在新构建上重新测量，仍会验证约束与覆盖，违例计入结果。加上后还会逐项对照仓库归档，允许编译器自身摘要不同。
