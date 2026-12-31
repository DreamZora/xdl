# 53a　保留原始 iCE40 模型的冷启动回放

**在已验证的 HX1K 网表与测试台上，显式选 Icarus 12.0 的 `-g2005` 即可保留模型原文并通过全部冷启动观察。** [52cold](stage-52cold.md) 六份网表各跑两条轨迹，原始 Yosys 0.52 `cells_sim.v`、网表、测试台和输入逐字节不变。没有预热、强制引脚、补初值或替换 X。`-g2012` 仍能复现旧故障。该选项影响整个仿真单元，只适用于确认可以采用 Verilog-2005 语义的输入。

## 为何语言模式影响初始值

[Icarus 的语言版本选项](https://steveicarus.github.io/iverilog/usage/command_line_flags.html)区分 `-g2005` 和 `-g2005-sv`。两者在此处产生不同结果。检查 [Icarus v12_0 声明初始化](https://github.com/steveicarus/iverilog/blob/v12_0/elaborate.cc#L6693-L6701)和[组合过程调度](https://github.com/steveicarus/iverilog/blob/v12_0/elaborate.cc#L6064-L6102)，SystemVerilog 模式会给变量声明初始化过程加 `_ivl_schedule_init`。组合过程则尽早进入事件等待。上游修订 [061649c](https://github.com/steveicarus/iverilog/blob/061649c96b384c1a7611e2a99a9093c296a57d03/elaborate.cc#L9915-L9924)也保留该条件。主线只做源码检查，实际运行使用 12.0。

[Yosys 的逻辑单元](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L2172-L2188)在声明时把输出寄存器初始化为零。[输出脚](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/ice40/cells_sim.v#L75-L87)用 `always @*` 选择输出。初始化先完成时，输入保持为零可以不触发已经开始等待的过程。`-g2012` 生成的 VVP 每个逻辑单元有一个 `$init` 线程，六份电路各 207～258 个。`-g2005` 在这些电路上均为零个，初始化过程仍执行，首次零值能到达输出脚。

[现随 I/O 包交付的探针](../extensions/ice40/io/pin.v)同时观察直接输入和 `ICESTORM_LC` 寄存输出，两个引脚模式均为 `011001`。1 ns 和 11 ns 内部寄存值都为 0，`-g2012` 下两脚均为 X，`-g2005` 下均为 0。21 ns 直接输入拉高，31 ns 寄存输出也拉高。61、71 ns 的直接输入 X、Z 均在两种模式原样输出。上游 Yosys 固定修订 [af1f8ac 的 SB_IO](https://github.com/YosysHQ/yosys/blob/af1f8ac0d64f77b60b09d7a601bcbd9be7da8296/techlibs/ice40/cells_sim.v#L75-L87)仍有相同选择过程。使用该文件实跑探针，两种模式分别与 0.52 一致，未将该修订纳入正式工具的模型清单。

## 直接使用

[iceio](../xumi_tools/iceio/__main__.py)只接收可信、自包含的网表、测试台和数据文件。需要 Icarus 12.0 stable 以及 SHA-256 为 `b5b2bcd86c0d6eea269015aaebff1d5fb66e7ec3f7eded0bde07406e5ac99527` 的 Yosys 0.52 原模型。命令接受 `--mode verilog-2005` 或 `--mode systemverilog-2012`，没有自动切换。每份输入都先跑探针。以下用 [52R 的重建目录](../experiments/stage52ram/README.md#从仓库根复现)举例。这里的 `internal.log` 已由 39b 独立数组模型核对，自己的工程应提供独立生成的正确输出。

```bash
d="$p/rebuild/256_forward_sv"
model="${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v"
python3 -m xumi_tools.iceio --mode verilog-2005 --model "$model" \
  --netlist "$d/routed.v" --bench "$d/bench.sv" --input "$d/stimulus.txt" \
  --expected "$d/internal.log" --out "$p/io-verilog"
```

输出目录必须尚未创建。`--top` 默认 `tb`。`--input` 可重复，按文件名复制。测试台应自带判据所需的观测输出，不依赖原工作目录。工具在新目录运行本地可信代码，不提供安全沙箱。模型原文件和副本的摘要均须匹配，完整 UTF-8 标准输出逐字比较，空预期被拒绝。退出码 0 表示轨迹匹配，1 表示首差，2 表示工具、输入或探针失败。查看 `results.json` 的原始输入摘要、实际方言、探针、启动线程数、编译警告和首差，完整日志在 `run.log`。

不要为需要 SystemVerilog 行为的设计强行选择旧方言。实际用含 `always_comb` 的独立测试台调用 `verilog-2005`，编译失败且工具退出 2。Icarus 在该模式仍接受本次测试台中的 `.*`，其他工具不保证兼容。未知器件包、DDR、三态控制、不同引脚连接和实物上电行为仍需独立验证。

## 全量复验

[驱动](../experiments/stage53io/__main__.py)直接调用公开命令，逐项核对两种模式的退出码、所有展开单元、输入摘要、完整输出和首差。基础与扩展各六例。每种模式共 166,368 拍、332,724 次双字观察。[实测数据](../experiments/stage53io/results.json)两次运行逐字节一致。

| 轨迹 | `verilog-2005` | `systemverilog-2012` |
| --- | --- | --- |
| 基础 27,690 次观察 | 全部匹配 | 每份 94 个未知位样本 |
| 扩展 305,034 次观察 | 全部匹配 | 每份 822 个未知位样本 |
| 第 5 拍把 `1231` 写成 `1230` | 六例均在第 9 行即该拍沿后拒绝，下一拍延迟口也捕获错误 | 原始故障已在首拍出现，此注错只评估通过冷启动的路径 |

两组正常轨迹在 `-g2012` 的首差均是第 1 拍沿后 `delayed` 全 X。`-g2005` 使用原库，轨迹与独立预期、52cold 的单行对照完全相同。两组各自保留 Icarus 对 `q` 和 `delayed` 的转双向端口警告。

```bash
python3 -m unittest discover -s experiments/stage53io -t .
python3 -m experiments.stage53io --build "$p/rebuild" --model "$model" \
  --out "$p/check-io" --jobs 6 --compare
```

## 另一个四态仿真器

[CVC 7.00b 源码修订](https://github.com/cambridgehackers/open-src-cvc/tree/1c5e043ec33ef6f1fdbf38565501c944893a83cf)通过 52cold 单脚 7 个观察。`256_forward_sv` 原测试台的 `.*` 报 1052，显式连接后原库的空宏报 995。诊断试验仅展开端口并用 Icarus 预处理该模型。3,079 个观察中 3,073 个含 X，首次在第 2 拍沿后。只读探针看到空接 LUT 输入在 CVC 为 X、Icarus 为 Z，差异传到 RAM 读使能。两边的物理数组第 0 字都已初始化为 `628d`。此路径保持失败。

[可选对照](../experiments/stage53io/alternates.py)使用已在本地构建的可信 CVC 程序和上述 Yosys 上游文件，不修改系统安装。它独立核对主线探针与 CVC 反例，[归档](../experiments/stage53io/alternates.json)只保存摘要和观察。

```bash
python3 -m experiments.stage53io.alternates --build "$p/rebuild" --model "$model" \
  --upstream "$yosys_head/techlibs/ice40/cells_sim.v" --cvc "$cvc64" --out "$p/alternates"
cmp "$p/alternates/results.json" experiments/stage53io/alternates.json
```
