# 第十阶段　从 Xumi 源文件到 STA

## 先验合同

按[路线图](roadmap.md#从可用的前端走到网表和器件)、[时序意图](timing.md)和[目标扩展](target-extensions.md)独立验收两条方言。约束出自 Rust 的 `--emit timing`，硬件来自同一次源码快照的 Verilog 和直接字级 RTLIL。使用第九阶段的三类包，适配放在工程和外部工具中。本阶段不改语言或 Rust 核心。

### 10a　SDC 和 OpenSTA

1. 先跑[五例漏检对照](../experiments/sta_probe/README.md)与[三个 SG13G2 角](../experiments/sta_probe/ihp/README.md)，核实本地工具版本、库内容和已知反例。后续两条路径独立从 Xumi 出发。
2. 顶层 `PipeAdd` 将 4 位 `lhs`、`rhs` 各自采入寄存器，由 5 位寄存器保存带进位的无符号和并输出 `sum`。只有上升沿主钟 `clk`，不含异步控制、复位和获准例外。用 Yosys 与 ABC 映射至 SG13G2 典型角库。保留映射网表、逻辑位和实际引脚的对应关系。按位检查 13 个时序单元，独立检查加法功能。
3. 预期路径由算术关系给出。每个输入位至对应输入寄存器共 8 对，每个结果寄存器至同位输出共 5 对。每个操作数的第 i 位影响第 i 至第 4 位结果，两个操作数共 28 对寄存器间路径。每角逐对查最小、最大各一次，共 82 项，起止均参考同一上升沿。另查实际时钟、周期、波形与端点集合。覆盖按源和终点配对，不能用约束中选到的对象反推预期。
4. 同一份映射网表在快、典型、慢三角各自独立分析。先用 10 ns 周期，再仅收紧至 1 ns，要求至少一个角的寄存器间最大检查从满足变为违例。两次保留相同 I/O 预算、负载与转换时间。最差路径要能回到 Xumi 状态、位、源行和时钟声明。报告保留原文、工具与输入摘要、阶段、单位和角。分析为 L2、理想时钟，未提取布线寄生。
5. 以宽松周期做两个独立负例。省略 `sum[4]` 的 I/O 预算，另在完整约束上误切一个低位至进位寄存器的源终点对。前者漏一个输出的两项检查，后者保留所有端点且漏该对两项。工具成功、其余裕量为正仍须报告覆盖缺失。还要拒绝过期或缺项报告、换错库与未支持的时钟沿。不同目标和约束变更不得复用旧证据。

### 10b　XDC

单独生成并检查 XDC 的时钟、波形、端口位选择、延迟方向、最小和最大值及符号。变异用同数量的错误位、错误时间和漏项。优先使用 Vivado 检验识别和生效范围。没有该工具或没有覆盖证据时，明确标为未核实，不能由文本、Tcl 语法或 OpenSTA 的结果推定厂商工具已经生效。

## 实测结果

**10a 通过。10b 已交付 XDC 文本及参数核对，Vivado 生效范围未核实。** [工程](../examples/stage10/xumi.toml)用 [9a 包解析器](../experiments/project_manifest/targets.py)锁定器件、寄存器原语和工具。Liberty 另按[三份原始摘要](../experiments/sta_probe/ihp/check.py)逐个核对。[源码](../examples/stage10/PipeAdd.xum)无复位，专用入口以 `--events` 检查六次事件，前三次期望未知值。通用清单入口采用的 `--sim` 需要同步复位，因此这里仅复用它的声明快照。Xumi 编译和映射复核均在空 `PATH` 下调用 Rust 二进制。

### 从仓库根复测

需要 Python 3.11+、Rust、Yosys 0.52、同版 `yosys-abc`、Icarus 12、OpenSTA 2.0.17，另用 Tcl 8.6 独立验证 XDC 参数。按[下载步骤](../experiments/sta_probe/ihp/README.md#复现)设置 `libs` 并准备三个 SG13G2 Liberty 文件。三个角共用一份以典型角映射的网表。10b 可在缺 OpenSTA 和器件库时单独执行。

```sh
cargo build --locked --release
python3 -m unittest discover -s experiments/stage10 -t .
python3 -m experiments.stage10 --compiler target/release/xumi --libs "$libs" --compare
python3 -m experiments.stage10.xdc --compiler target/release/xumi --compare
```

每次在 `target/stage10/` 新建独立目录。10a 的 `project/{v,rtlil}/` 有实际综合脚本、网表、各角的 SDC、Tcl 和完整日志。重跑某一场景可在该目录内执行 `sta -no_init -no_splash -exit slow_1p08V_125C-tight.tcl`。去掉 `--compare` 仍校验全部合同和故障。加上后另比[原始归档](../experiments/stage10/evidence/report.json)，允许 Rust 二进制自身摘要不同，仍比较其产物、输入、模型、工具、路径和报告摘要。10b 有独立[文本记录](../experiments/stage10/xdc_evidence/report.json)。

### 10a　哪条路径最慢

[两条实现](../experiments/stage10/build.py)在验证源码和 `netmap` 之后各自交给 Yosys。映射后均为 17 个组合单元、13 个寄存器，异步复位引脚接非活动常量。用 Liberty 生成逻辑模型，Icarus 对两份映射网表分别穷举 256 个加法输入，按流水延迟检查初态和全部结果。仅换时钟文件时两种 Rust 输出分别逐字节不变，STA 直接沿用原映射。

输入转换时间 0.1 ns，输出负载 0.05 pF。对 [Verilog](../experiments/stage10/evidence/v/mapped.v) 与 [RTLIL 直出](../experiments/stage10/evidence/rtlil/mapped.v)各运行 3 角 × 4 场景。下表列出每角最差裕量，单位 ns。两条链路逐对一致。

| 角 | 10 ns 最小 | 10 ns 最大 | 1 ns 最小 | 1 ns 最大 | 收紧后违反最大检查的源终点对 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 快 | +0.127701 | +9.386134 | +0.127701 | +0.386134 | 0 |
| 典型 | +0.164045 | +9.073384 | +0.164045 | +0.073383 | 0 |
| 慢 | +0.187212 | +8.533904 | +0.187212 | −0.466097 | 16 |

两档三角的每次正常运行均取得 82/82 项。最差路径从 [left 的第 0 位](../examples/stage10/PipeAdd.xum#L8)发出，经[加法](../examples/stage10/PipeAdd.xum#L13)到达 [total 的第 4 位](../examples/stage10/PipeAdd.xum#L10)，时钟取自 [p1.xumt](../examples/stage10/p1.xumt)。慢角数据在 1.229930 ns 到达，建立时间要求 0.236167 ns，截止时间为 0.763833 ns。Verilog 对应 [g33/Q → g32/D](../experiments/stage10/evidence/v/slow_1p08V_125C-tight.txt)，直接输出对应 [g32/Q → g44/D](../experiments/stage10/evidence/rtlil/slow_1p08V_125C-tight.txt)。[位映射](../experiments/stage10/evidence/rtlil/mapping.json)按 Q 接线匹配，不能跨网表沿用枚举名。

[检查器](../experiments/stage10/analyze.py)分别查时钟、上升沿寄存器集合、起止引脚、路径类型、参考边沿、输入到达和输出要求。对每对取最差 min 和 max，详见 [Verilog](../experiments/stage10/evidence/v/slack_ns.tsv) 和 [RTLIL](../experiments/stage10/evidence/rtlil/slack_ns.tsv)。未枚举同一对的每条内部逻辑支路，也未覆盖寄生提取、传播时钟或物理签核。16 是源终点对数，不代表 16 个不同终点。

- 两条链路三个角中，[漏掉进位输出](../experiments/stage10/evidence/v/missing.sdc)都产生两个告警和 80/82 覆盖。[误切特定寄存器对](../experiments/stage10/evidence/v/cut.sdc)也都为 80/82，工具无告警，其他源到相同终点仍在。两类反例进程均成功退出，剩余裕量全部为正。
- 真实报告再注入旧构建、漏一项、尾部截断、同数量换终点、换参考沿和改生效延迟，两个入口各拒绝六项。导出遇到未支持的下降沿、非精确单位或缺预算会报错。
- 本版 OpenSTA 读取拼接左值时曾出现退出码为零且日志有 `Error:` 的情况。适配器用 `write_verilog -simple-lhs` 导出，并对任何工具错误和不完整报告拒绝放行。

### 10b　XDC 的验证边界

[独立入口](../experiments/stage10/xdc.py)基于同一 Timing IR 导出 [10 ns](../experiments/stage10/xdc_evidence/base.xdc) 和 [1 ns](../experiments/stage10/xdc_evidence/tight.xdc) 两份 XDC。用 Tcl 记录替换后的命令参数，与独立板级预期核对。每份一个时钟和 26 条逐位输入输出延迟。错位、反号、错误时钟对象、反向、错误波形、漏最大值，合计 12 例均检出。未找到 Vivado，当前只能确认这组命令参数和 Tcl 引用，尚不能判断厂商设计库的对象匹配、约束优先级与实际覆盖。
