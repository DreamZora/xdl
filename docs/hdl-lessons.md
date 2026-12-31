# 参数化 HDL 的经验与反例

Xumi 要让设计者直接表达一族电路，并让工具在出错时指出哪次实例化、哪个参数、哪条连接导致了问题。下文的源项目行为有原始链接。给 Xumi 的做法均为待验证的设计建议，示例只描述行为，不规定语法。

## 哪些抽象值得保留

| 设计问题 | 已有做法 | 用来检验 Xumi 的问题 |
| --- | --- | --- |
| 一份定义表达多种电路 | Chisel 的[参数化 FIFO](https://www.chisel-lang.org/docs/explanations/polymorphism-and-parameterization)让元素类型和深度独立变化。[层次 API](https://www.chisel-lang.org/docs/cookbooks/hierarchy)把定义和实例分开，`Instantiate` 对同组参数只展开一次。 | 一个 FIFO 能否同时支持标量与结构体？一千个实例只有两类参数时，能否复用定义、保留独立状态并报告实际展开次数？ |
| 何时确定电路结构 | SpinalHDL 的[参数化](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/parametrization.html)可用 Scala 循环、条件和外部输入。其[组件构造参数](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/components_hierarchy.html)在展开时确定，输出的 HDL 已特化。 | 区分类型、展开期常量和逐周期信号。明确哪些参数会传到外部 IP。改变一个外部输入后，缓存能否只使依赖项失效？ |
| 可选端口与类型约束 | SpinalHDL 的 `generate(false)` 产生 `null`，也可用 `Option` 表达缺失。[Veryl 泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)提供独立语言中的实参约束和派生常量。 | 关闭校验位却仍引用该端口时，能否同时指出使用点与使其消失的参数？比较显式可选类型和条件化接口的诊断成本。 |
| 时序与协议 | SpinalHDL 的[时钟域](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/clock_domain.html)组合时钟、复位与使能。[Stream](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/stream.html)在 valid 和 ready 同时有效时传输，阻塞期间载荷能否变化还取决于接口契约。 | 能否从端口查出时钟和复位来源？能否拒绝未经处理的跨域连接？为明确要求阻塞时载荷稳定的接口测试反压，避免把该约束强加给所有接口。 |
| 反查和交叉验证 | [Veryl 源映射](https://doc.veryl-lang.org/book/06_development_environment/12_source_map.html)可将生成的 SystemVerilog 位置映回源代码。[XLS](https://google.github.io/xls/interpreters/)支持把 DSLX 执行结果与 IR 解释或 JIT 执行比较。 | 同一行生成 16 个实例后，能否由外部错误反查具体实例与参数？多个执行器结论一致时，是否还有独立于前端的行为预期？ |

## 历史问题如何变成回归用例

### 宿主类型推断改变了硬件接口

[Chisel 3.4 到 3.5 的迁移指南](https://www.chisel-lang.org/docs/appendix/upgrading-from-chisel-3-4)记录了一个兼容性问题。生成器用条件选择两个端口相同的模块。旧写法依赖 Scala 的结构类型推断，在 3.4 已有警告，到 3.5 访问 `io` 时出现类型错误。指南给出的解决方式是显式提供公共接口。

**Xumi 反例**。定义两个实现，先让它们满足同一接口，然后只改变一侧端口的方向或宽度。检查成功例与失败例，报告冲突字段、两端声明和实参。接口相容性由 Xumi 自己规定，避免让编译器实现语言决定它。

### 运算结果和连接宽度是两次决定

[Chisel 位宽规则](https://www.chisel-lang.org/docs/explanations/width-inference)中，普通加法与扩位加法的结果宽度不同。[Connectable](https://www.chisel-lang.org/docs/explanations/connectable)还对连接中的隐式截断作了单独限制。这是语义选择。另一个真实缺陷见 [SpinalHDL v1.12.3](https://github.com/SpinalHDL/SpinalHDL/releases/tag/v1.12.3) 修复的 [AFix 取负问题](https://github.com/SpinalHDL/SpinalHDL/pull/1729)，旧实现假定有符号数取负总会扩一位，忽略了声明值域。

| 分开测试的操作 | 给定契约下的独立预期 |
| --- | --- |
| 8 位无符号 255 与 1 相加 | 选择模 256 加法得 0，选择全精度加法得 9 位的 256。两种行为各有用处，默认规则待决。 |
| 9 位结果 256 接入 8 位端口 | 先检验上游仍为 256。若提案禁止隐式窄化，应定位到连接。显式取低 8 位得 0。 |
| 对整数区间取负并求最小精确补码宽度 | `[-128,127]` 变成 `[-127,128]`，需 9 位。`[-127,127]` 取负后仍只需 8 位。此例只针对值域推导。 |

### 后端迁移暴露了测试依赖

[Chisel 5 切换到 CIRCT 的迁移说明](https://www.chisel-lang.org/docs/appendix/migrating-from-chiseltest)记录了依赖旧 Scala FIRRTL 编译器的测试基础设施所受的影响。[CIRCT 的 FIRRTL 设计说明](https://circt.llvm.org/docs/Dialects/FIRRTL/RationaleFIRRTL/#name-preservation-modes)还记录了调试和发布输出的初始化差异曾妨碍重现失败，后来保证相同种子下寄存器随机初值一致。

**Xumi 反例**。固定输入、初始状态、时钟边沿、复位、采样点和种子，在调试与优化路径重放。用端口事件比对可观察行为。追踪文件可以不同，首个失配周期应可复现。随机种子之外也保存触发失败的实际向量，防止生成算法变化。

### 一致的后端也可能共享错误

[SpinalHDL v1.13.0](https://github.com/SpinalHDL/SpinalHDL/releases/tag/v1.13.0)修复了 TileLink 库对突发地址的错误处理。库曾逐拍递增地址，正确行为是保持首拍地址。问题发生在协议库，生成器可能完全忠实地执行了错误描述。

**Xumi 反例**。给一个要求固定地址的四拍事务插入两拍反压，独立检查实际完成的四次传输都携带首地址。故意引入逐拍加一的错误，确认测试能抓住它。只对比两个共用前端的后端会漏掉这种错误。

### 增量编译的边界穿过模块接口

[Chisel 增量编译讨论](https://github.com/chipsalliance/chisel/discussions/2058)指出组合环、常量传播和死代码删除都有跨模块依赖。[Bazel 与 ChiselSim 的集成讨论](https://github.com/chipsalliance/chisel/discussions/5060)描述了把模型构建嵌在测试执行中带来的缓存困难。两处记录反映当时的工程问题，不能据此推断当前版本的耗时。

**Xumi 反例**。顶层把子模块输出经取反接回输入，子模块起初用寄存器隔开反馈。只把子模块改成直连，端口完全不变。干净构建和增量构建都应识别新的组合环并指出路径。改回寄存器后两者都应恢复通过。另测只换运行时激励，验证复用模型后没有残留状态。

## 优先验证的设计取舍

先用宽加法、带使能寄存器和参数化 FIFO 验证上面三个层次的行为，再考虑更强的元编程。每种新抽象都应给出等价的基础写法、能省掉的重复描述、一个失败示例和展开规模。若两种写法同样简短，比较代理能否依据第一条诊断准确修复，以及编译器需要重新分析多少内容。测量方法见[编译与仿真评估](compiler-evaluation.md)。
