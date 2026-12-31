# 从 Xumi 时序语义到 RTL、门级与仿真

**建议先把时钟事件和状态边界留在电路中间表示（IR）里。** RTL、网表和仿真可以从同一份已检查的电路分支生成。[第四阶段验收](../compiler-evaluation.md#第四阶段输出规划)覆盖 Verilog-2001 `.v`、SystemVerilog `.sv`、字级 RTLIL、[通用门网表](../gates.md)与[二态本机仿真](../native.md)。现有本机模型由 Clang 编译，下面的 CIRCT 与 LLVM ORC 接入方案尚未实测。

## 哪些语义必须由 Xumi 保留

[MLIR 的操作定义](https://mlir.llvm.org/docs/DefiningDialects/Operations/)允许给操作声明类型、约束和自定义验证器。[CIRCT Seq](https://circt.llvm.org/docs/Dialects/Seq/)区分时钟反相、门控和分频，`seq.firreg` 表示上升沿寄存器，可带同步或异步复位。Xumi 可以复用这些表示，同时自己检查以下关系。

- 在域上记录时钟来源、有效沿、复位极性、断言与释放规则。数据路径上保留源域、目的域及同步器的位置。共同频率不能推出相位关系。跨域检查须穿过别名和组合依赖，报错指向原始连接与实例。
- 区分边沿寄存器、透明锁存器与双沿更新同一状态。负沿可在目标支持时用极性位表达。双沿状态若没有等价目标原语，保留行为模型并拒绝综合，拆成两个单沿寄存器会改变状态数量和反馈路径。
- 在电路层确定读取旧值、提交新值的时刻，再向 LLVM 生成仿真计算。位宽和异常边界也要先定义，例如 [LLVM 右移](https://llvm.org/docs/LangRef.html#lshr-instruction)在移位量达到位宽时产生 poison。若 Xumi 要求返回零，需要显式保护。

## RTL、门级与综合接口

**RTL。** [CIRCT 的 Verilog 导出器](https://circt.llvm.org/docs/VerilogGeneration/)负责关键字冲突、名称和下游方言兼容。可将它与现有直接输出器并行对照。每种配置都保留源位置映射，验证同样的输入向量和复位时序，不能用输出格式选项改变电路行为。

**门级。** [circt-synth 手册](https://circt.llvm.org/docs/Tools/circt-synth/)目前只承诺组合逻辑综合，默认产生与门和反相边组成的图。若选这条路，需要在寄存器和锁存器处切分组合逻辑，保存状态单元、使能及复位，再重连网表。

**综合接口评估。** 现可从 Xumi 硬件 IR 直接生成 [Yosys RTLIL](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/more_scripting/load_design.html) 文件 `.il`，用 `read_rtlil` 读回，和两种 RTL 入口走相同的综合流程。[配对测量](../backend-measurements.md)显示字级 RTLIL 读回更快，端到端收益因电路而异。保留为可选接口。字级表示和单比特门网表可使用相同文本格式。

[Yosys 单元手册](https://yosyshq.readthedocs.io/projects/yosys/en/latest/cell/word_reg.html)区分 `$adff`、`$dlatch`，还区分复位优先的 `$sdffe` 和使能优先的 `$sdffce`。映射错误可能只在禁能与复位重叠时暴露。交付工艺网表还应固定目标库，按[映射流程](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/techmap_synth.html)检查触发器和组合门覆盖，列出残留的未映射单元。

## 用同一条轨迹验证仿真调度

[Arcilator](https://circt.llvm.org/docs/Dialects/Arc/)把电路状态转移经 LLVM 编译为本机对象。[LowerState 源码](https://github.com/llvm/circt/blob/5dc62fe/lib/Dialect/Arc/Transforms/LowerState.cpp#L323-L349)保存上一时钟值来识别上升沿，并区分新旧值阶段。值得注意的是，修订 `5dc62fe` 的 [StripSV](https://github.com/llvm/circt/blob/5dc62fe/lib/Dialect/Arc/Transforms/StripSV.cpp#L135-L149) 会拒绝异步复位的 `firreg`，见[问题 10186](https://github.com/llvm/circt/issues/10186)。把异步复位强制当同步复位会丢失停钟期间的行为。更换版本后应重测这一例。

对照 [Verilator 的 C++ 接口](https://verilator.org/guide/latest/connecting.html)，先设置数据和控制并调用一次 `eval()`，再同时修改该时刻的时钟并求值。避免逐域调用导致后一个域提前看到新数据。它[主要采用二态仿真](https://verilator.org/guide/latest/languages.html)，未知初值另做四态对照。

若自建事件调度器，纯单沿电路可按拓扑顺序计算组合逻辑，收集下一状态后统一提交。增加锁存器和异步复位时，调度器还要响应门控电平、数据和复位的变化。组合逻辑驱动透明锁存器时，即便时钟完全静止，也要沿受影响的路径传播到稳定。对无法稳定的环路，应报告参与的信号与源位置，并保存最后一轮变化，不能将达到迭代上限当成成功收敛。

沿用[时钟与复位契约](../clocking.md)，在后端接入时逐项验收。

| 激励 | 可判定的结果 |
| --- | --- |
| 同时触发源域正沿和目的域负沿，交换域的声明顺序重跑 | 接收端首级采到源端旧值，两次轨迹相同 |
| 目的域停钟时断言异步复位，随后撤销，恢复时钟 | 立即复位，停钟时保持复位，按约定级数同步释放 |
| 在两沿之间多次翻转数据，分别打开与关闭锁存器 | 打开期间逐次跟随，关闭期间保持，双沿寄存器只在边沿改变 |
| 使能为零时施加同步复位，再解除 | 有效沿后呈复位值，禁能期间继续保持 |

先核对首个分歧事件，再分别测模型构建、首次有效结果与稳态吞吐。数字轨迹无法验证亚稳态或物理时序收敛。
