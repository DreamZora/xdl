# 无 Scala 的编译与仿真方案评估

**状态**　Xumi 独立定义语法、参数展开和硬件语义。编译、生成和仿真路径脱离 Scala。[第一阶段原型](ir.md)已有带类型的单模块硬件 IR、SystemVerilog 输出和二态测试求值器。[第二阶段](modules.md)增加了多文件层次 IR、按实参特化和进程内增量复用。[第三阶段](storage.md)加入 RAM、队列与跨域通道，并在 Yosys 综合后的通用网表上重放测试。[第四阶段](#第四阶段输出规划)完成两种 RTL、字级 RTLIL 和直接门级输出，并实现 Clang 二态本机仿真原型。[正式架构](architecture.md)已选 Rust、自有硬件 IR、解释与 ORC 仿真、直接输出和可选 CIRCT。以下是原型证据与后续验证计划。仓库中的独立 LLVM 实验只覆盖两条整数运算。

## 第四阶段输出规划

**第四阶段原型已验收。** 保留 SystemVerilog 作为默认输出，需要 Verilog-2001 时用 `--emit v`。两种 RTL 和两种 `.il` 共用[已检查的硬件图](ir.md)，在[导出时](../experiments/syntax/outputs.py)选择目标。字级 RTLIL 读回更快，总等待时间随电路变化，保留为可选的 Yosys 接口。

| 目标 | 命令行选项 | 实现和适用范围 |
| --- | --- | --- |
| Verilog-2001 `.v` | `--emit v` | 用定宽中间连线保留截断与扩位边界，锁存和循环使用 Verilog-2001 语法 |
| SystemVerilog `.sv` | 省略选项、`--emit rtl` 或 `--emit sv` | 默认带[源码注释](rtl-readability.md)，关闭注释后 115 份早期 RTL 基线逐字节一致 |
| 字级 RTLIL `.il` | `--emit rtlil` | [直接导出](../experiments/syntax/rtlil.py)宽位运算、层次连接、触发器、锁存和 `$mem_v2` |
| [通用门网表](gates.md) `.gates.il` | `--emit gates` | 直接构造单比特门和状态单元，以 RTLIL 文本保存，存储器也按位展开 |

`-o` 只指定文件名。`--emit ir` 仍导出 Xumi 的 JSON 硬件图。`--sim-rtl` 仅用于 RTL 仿真，允许同一状态由双沿触发。未加此选项的双沿设计以及两条 `.il` 路径上的双沿设计均报 `E_TARGET`。

从仓库根运行。生成文件只需 Python 3.10+，前两项专项回归需要 Icarus 12.0 和 Yosys 0.52 或兼容版本。本机验收另需 Linux 和支持 C23 `_BitInt` 的 Clang。详细数字与原始采样可查[后端测量](backend-measurements.md)、[仿真测量](native-benchmark.md)和[代理任务](agent-trials.md)。

```sh
python3 -m experiments.syntax examples/blink/next.xum --emit v -o blink.v
python3 -m experiments.syntax examples/blink/next.xum --emit sv -o blink.sv
python3 -m experiments.syntax examples/blink/next.xum --emit rtlil -o blink.il
python3 -m experiments.syntax examples/blink/next.xum --emit gates -o blink.gates.il
yosys -p 'read_rtlil blink.il; hierarchy -check -top Blink; check -assert; stat'
python3 -m experiments.syntax.check_formats
python3 -m experiments.syntax.check_lowering
python3 -m experiments.syntax.check_native
```

### 两种 RTL 的共同验收

[双格式专项](../experiments/syntax/check_formats.py)中两种格式各通过 42 份源例、108 组配置、11,238 个向量，外加 190 组嵌套位宽样本、保留字层次、时钟和存储专项。Yosys 对照两种格式的 108 组同拍等价检查全部通过。故意把 SystemVerilog 位宽转换放进 `.v` 时，严格解析按预期拒绝。

1. **按语言检查。** 对 `.v` 运行 `iverilog -g2001 -tnull`，对 `.sv` 运行 `iverilog -g2012 -tnull`。只传入设计文件，避免测试台开启 SystemVerilog 模式掩盖 `.v` 的语法错误。重点验证位宽转换、透明锁存、掩码写循环和保留字转义。
2. **按行为对照。** 两种输出分别跑[共同电路](syntax-results.md)、[时钟](clocking.md)、[层次实例](modules.md)和[存储与跨域](storage.md)回归。使用独立预期，核对位宽与溢出、有效沿、复位优先级、同址冲突、握手交付和综合网表重放。保留双沿状态默认拒绝综合的负例。遇到不支持的构造要定位到源码，禁止静默改变语义。
3. **按入口检查。** 单文件、`--lib` 工程和增量会话应支持相同的格式选择。输出缓存键包含格式和源码注释开关，在同一进程按 `.sv → .v → .sv` 切换，逐次与对应格式的干净构建核对。

### RTLIL 评估

对同一顶层和参数，比较 `Xumi IR → .il → read_rtlil`、`Xumi IR → .v → read_verilog` 和 `Xumi IR → .sv → read_verilog -sv`。固定 Yosys 版本、后续综合脚本和目标约束。由 Yosys 读入 RTL 再写出的 `.il` 仅用作对照，直接导出路径应独立测量。

先核对层次、时钟与复位极性、存储端口和状态单元，重放同一批独立激励，报告等价检查结果及不支持项。再分别记录导出时间、文件大小、读回时间、综合耗时、峰值内存和单元统计。分别从冷启动和一次编辑开始计时，直到取得首份通过验证的网表。给出适用负载、兼容风险和维护成本，单列采用建议。`.il` 属于综合中间表示，直接门级输出仍需独立验收。

[直出专项](../experiments/syntax/check_lowering.py)对字级 RTLIL 和门网表各运行 108 项同拍等价检查。以 SystemVerilog 为参考，在 `proc; opt_clean` 后用 `equiv_make` 按同名状态点配对，运行 `equiv_simple` 和 `equiv_status -assert`，故意把两个仲裁授权接到同一信号时两种路径都拒绝。该检查覆盖未重定时的共同电路。试验中若先做 `opt; techmap`，单独运行 `equiv_simple` 会在 36 组 `next` 中留下 19 组未证明。为解决这一问题，在 `proc; opt; techmap; opt_clean` 后另用 `equiv_make -make_assert` 生成断言，要求断言非空。组合电路用 SAT 检查，单时钟同步复位电路约束首拍 `rst=1`，从第二拍开始执行基例检查与时间归纳。两条路径各通过 108 组，改错复位值或计数步长均被拒绝。该证明限定在共同清单、二态逻辑和上述映射步骤，物理时序、四态行为、完整综合优化流程及多钟存储专项另行评价。

两条直出路径分别由 Yosys 单独读回、检查结构并执行 `synth -noabc`。Icarus 只读取综合后的设计与独立测试台。每条路径均通过 11,238 个基础样本、190 个嵌套位宽样本、6 组时钟专项、64 个计数器实例，以及 45 组 RAM、21 组同步 FIFO、事件桥和 9 组异步 FIFO。同步 FIFO 在[第三阶段](storage.md)之外增加了深度 16。字级路径保留 1 读 1 写端口，门级路径检查只包含细粒度单元与用户实例。尚未做工艺库映射或物理时序验证。

### 仿真与代理修复

[本机仿真](native.md)用 Clang 编译 C23 模型，108 组共同配置和 6 组事件测试通过。复用模型并重放预打包的 4 位计数器轨迹时，786,432 拍的中位数为 6.437 ms。冷启动到第二拍为 209.195 ms，Python 直接求值为 91.196 ms。选择路径时应考虑是否需要重编译、输入打包和四态语义。含未初始化存储、层次实例和跨域通道的设计继续走 RTL 验证。

[三项代理首稿](agent-trials.md)使用预先冻结的输入和评分器。生成、诊断修复和行为修复各一题。两种 RTL、两种 `.il` 和本机仿真各通过 1,188 个样本。五次重放共用同三份答案。没有首稿失败触发二次尝试，当前无法估计反馈带来的修复收益。

## 后续比较

后续以已有直接求值、RTL 导出和 Clang 本机模型为基线，接入 MLIR/CIRCT 做小规模对照，测生成 RTL、验证和长时间仿真能复用多少基础设施。共同输入要保留位宽、符号、组合依赖、寄存器状态、时钟、复位、实例路径与源位置。可以直接复用合适的方言，先避免同时维护两套完整 IR。

| 目标 | 候选路径与已知能力 | 决定采用前要验证的事 |
| --- | --- | --- |
| 展开与检查 | Xumi 自己解析和求值。[MLIR 方言](https://mlir.llvm.org/docs/Tutorials/Toy/Ch-2/)允许自定义类型与操作。CIRCT 有 [HW](https://circt.llvm.org/docs/Dialects/HW/)、[Comb](https://circt.llvm.org/docs/Dialects/Comb/) 和 [Seq](https://circt.llvm.org/docs/Dialects/Seq/) 等硬件表示。 | 对照直接构造硬件方言与轻量自有表示。比较错误定位、启动、构建 IR、验证、序列化、内存和单模块修改的失效范围。 |
| 可综合 RTL | 按[双格式规划](#第四阶段输出规划)生成 Verilog-2001 和 SystemVerilog，对照直接输出器与 [CIRCT Verilog 导出](https://circt.llvm.org/docs/VerilogGeneration/)的适用范围。 | 生成物经独立工具解析、综合和行为检查。追踪输出位置回到源例。记录导出时间、输出体积和下游读取时间。 |
| 直接门级输出 | 从硬件表示直接构造门和状态单元，无需生成再解析 RTL。[circt-synth 文档](https://circt.llvm.org/docs/Tools/circt-synth/)目前只承诺组合逻辑，可生成以与门和可反相的边表示逻辑的图（AIG）。 | 分别验证组合图、含寄存器的通用网表、面向指定库的映射网表。覆盖复位、使能、存储器处理和不支持项。用 [Yosys 工艺映射流程](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/techmap_synth.html)作外部对照，记录库版本、未映射单元和面积、时序约束。 |
| 快速仿真 | 小用例比较解释执行与缓存复用。长用例评估 [CIRCT Arc 与 Arcilator](https://circt.llvm.org/docs/Dialects/Arc/) 将电路状态转移编译为本机代码的路径。自建即时编译器采用 [LLVM ORC](https://llvm.org/docs/ORCv2.html)。 | 分开测模型构建、启动、首个断言和稳态吞吐。对照相同激励下的外部 RTL 仿真，检查优化、追踪开关和重复运行是否改变行为。 |

LLVM IR 适合表达已经确定调度与状态更新方式的仿真计算。过早把电路转成顺序程序，会让并行连线、时钟和寄存器边界难以找回。用 LLVM 做仿真代码生成，也无需让 RTL 和门级输出绕经本机指令。[CIRCT 构建说明](https://circt.llvm.org/docs/GettingStarted/)指出其 LLVM 子模块记录了测试过的版本。试验时一起记录 CIRCT、LLVM 和 MLIR 的修订号，另计工具链构建成本。

## 已运行的小实验

在 Linux 上用 Python 3 标准库和带本机链接器的 Clang，从仓库根目录运行下面的命令。

```sh
python3 experiments/llvm_bits.py
```

[实验源码](../experiments/llvm_bits.py)把手写 LLVM IR 编译为临时共享库，并逐项与 Python 整数运算比较。选择两个**候选行为**。

- 对两个无符号 8 位数先零扩展到 9 位再相加，保留进位。先用 8 位相加再扩展会丢失进位。
- 对 8 位数逻辑右移，移位量大于等于 8 时约定输出 0。[LLVM 语言参考的 lshr 规则](https://llvm.org/docs/LangRef.html#lshr-instruction)将这种直接移位定义为 poison。示例先把实际移位量限定在范围内，再按条件选择输出。

本次在 x86-64 Linux、Clang 21.1.8、Python 3.14.4 上，两个操作在 `-O0` 和 `-O2` 下各通过 65,536 对输入，合计 262,144 次比较。另在临时副本中把加法改成 8 位，测试在 `1 + 255` 处检出 0 与 256 的差异。把超宽右移的返回值改成 1，测试在 `0 >> 8` 处检出差异。

这些结果只覆盖无符号二态算术。实验没有 Xumi 前端、RTL、网表或时钟调度，Python 调用共享库的耗时也不能用作仿真基准。

## 第一批可复现的工作负载

| 负载 | 改动或输入 | 必须观测的结果 |
| --- | --- | --- |
| 加法器 | 1、8、33、65 位，零、最大值与进位边界。再故意引入一次不合法连接。 | 对照数学预期、检查位宽和非法例的首条诊断。记录规模扩大时的展开与门数。 |
| 带使能寄存器 | 下表的单时钟短轨迹，再重复长序列。 | 各后端逐拍比较。改变实例数量，检查寄存器状态不会因定义复用而共享。 |
| 参数化同步 FIFO | 沿用[第三阶段](storage.md)深度 1、2、3、5、8、9，另测 16。分别修改内部逻辑和公共端口。 | 空时无旁路，满时允许同拍出入。独立队列模型检查顺序、丢失、重复与延迟。 |
| 重复层次 | 固定参数组合数，增加实例数。再固定实例数，增加参数组合。注入一次[跨模块组合环](hdl-lessons.md)。 | 记录唯一展开数、失效模块、峰值内存、首个错误及修复重跑时间。与无缓存构建比较。 |

寄存器样例选用 8 位数据、上升沿触发、同步高有效复位，复位优先于使能。输入在边沿前稳定，输出在该边沿更新完成后采样。这里明确给定单个夹具的行为，语言的默认复位方式仍待决定。

| 上升沿 | 复位 | 使能 | 输入 | 期望输出 |
| --- | --- | --- | --- | --- |
| 1 | 1 | 1 | 99 | 0 |
| 2 | 0 | 1 | 42 | 42 |
| 3 | 0 | 0 | 17 | 42 |
| 4 | 0 | 1 | 255 | 255 |
| 5 | 1 | 0 | 17 | 0 |

## 怎样确认真的加速

[SpinalHDL 的仿真后端说明](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Simulation/simulator_specifics.html)展示了生成 Verilog、编译 C++ 模型再绑定到宿主的启动成本，也[支持一次编译运行多组激励](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Simulation/bootstraps.html)。[Verilator 调优文档](https://verilator.org/guide/latest/simulating.html)说明更高优化等级可能拖慢构建，关闭断言还会掩盖错误。这些取舍需要分项测量。

1. **先验证正确性。** 固定同一输入、复位、采样点、断言、初态与未知值模型。分别报告通过、失败、跳过与不支持。小组合电路可穷举，更大设计做差分和适用的等价检查。时序等价需写明初始条件及允许的延迟。二态仿真无法证明四态语义，参考[Verilator 对未知值的说明](https://verilator.org/guide/latest/languages.html)。
2. **区分工作量。** 分测新进程且无项目缓存、同输入重跑、只改运行时激励、叶子逻辑改动、接口改动。注明是否常驻进程和操作系统缓存状态。模型构建与运行分开。缓存键涵盖会改变结果的源码、传递依赖、参数、编译选项、工具和目标版本。
3. **记录用户等待时间。** 从发起操作开始，分别量到第一条可修复错误、有效 RTL 或网表落盘、首个经核对的输出、短测完成。再拆出解析、展开、优化、导出、模型编译及加载耗时。并行阶段以墙钟为准。长测报告有效周期数、每秒周期数、峰值内存，波形开关分列。
4. **比较同等条件。** 记录修订号、命令、机器、线程、工具版本、设计规模、种子和原始样本。基线与候选交替运行，报告样本数及中位数，样本充分时再报 p95。电路质量用同一库与约束比较。保留失败样本和首个差异，不能通过减少检查来宣称等价提速。
5. **按任务选路径。** 设两种引擎的固定成本分别为 A、B 秒，每周期耗时为 a、b 秒。若 B > A 且 a > b，则约在 `(B - A) / (a - b)` 个周期后，第二种引擎收回额外启动成本。分别代入冷启动与模型复用的数据，再用实际短测和长测验证。建立基线后按负载设置回退阈值。

最终还要复测[代理完成一次正确修改的时间与通过率](ai-engineering.md)。若长仿真更快而日常修错变慢，应保留短任务的快速执行路径。
