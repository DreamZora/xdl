# 和 Xumi 目标相近的硬件语言与工具

调研于 2026-12-23。重点看独立语言、AI 能否快速纠错、参数化硬件、RTL 或门级输出和可验证的快速仿真。下文依据项目源码、手册、问题记录和作者论文。没有在相同机器上实测外部项目，不把各自报告的倍率拼成排行榜。“未确认”仅表示列出的证据没有覆盖该能力。

**最接近设计动机的是 Arch，最值得作为工具链对照的是 Veryl。** 前者直接面向 AI 生成的微架构，后者已有从类型检查、RTL 到内置仿真和门级探索的公开使用路径。Xumi 可以用“在保持逐拍语义和硬件代价的前提下，完成一次正确修改需要多久”作为验证方向。

逐项目的源码、修复、反例及 Xumi 验收建议见[专题与设计取舍](studies/README.md)。

## 面向 AI 生成硬件

### Arch

[项目仓库](https://github.com/arch-hdl-lang/arch-com)和[论文 v3](https://arxiv.org/html/2604.05983v3)描述了独立的寄存器传输语言，包含流水线、FIFO、FSM 和仲裁。它把驱动归属、时钟域及有效标记与数据写入的关系交给编译器检查。[CLI 源码](https://github.com/arch-hdl-lang/arch-com/blob/main/src/main.rs)包含检查、导出 SystemVerilog、C++ 模型仿真和有界形式检查。论文中的综合结果使用了外部 Yosys。

- **借鉴**　从最常出错的硬件关系入手。给 [pipeline](../examples/pipeline/next.xum) 的 `valid` 与相应数据级建立明确关联。若有效标记提前一拍，诊断同时指出两条更新。先用库契约或检查器原型测试效果，再考虑新增语言构造。
- **避坑**　有效性检查无法单独证明反压期间的载荷稳定。[仿真说明](https://github.com/arch-hdl-lang/arch-com/blob/main/doc/arch_sim_cocotb.md)的原生模型有二态限制。论文 §10.5 表 10 中，同一个 S2MM 功能的线程版与 FSM 版分别用了 4051 和 1002 个通用单元，作者将开销追溯到多份并行状态及仲裁。该数据只对应论文的两份设计，提示 Xumi 在增加抽象时同步看寄存器数量与逻辑复制。
- **评测边界**　论文 §11 说明了题目选择、工具链调整与评测过程。固定语言版本、隐藏验收用例和模型预算以后，才能用通过率回答 AI 初次生成和修复问题。

### Neosyn C⏚

[语言手册](https://neosyn.io/docs/language/tasks)用任务及周期边界表达时序，常量参数控制宽度与深度，不同实参生成特化模块。[公开编译器](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/README.md)可导出 Verilog，标准库另有许可且源码不可读。其[代理工具实现](https://github.com/Neosyn-Logic/cg-agent-kit/blob/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726/neosyn_fpga_mcp/cg_mcp_server.py#L3820-L4077)给代理提供工具能力探测、已验证示例与编译仿真入口。

- **借鉴**　让编辑器、代理和 CI 复用同一条命令，把支持的语义、实际后端、是否回退、首个错误位置和复现参数一起返回。优先向代理展示能在当前版本编译的反例与修复例。
- **避坑**　[3.6.0 变更记录](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/CHANGELOG.md#L17-L47)提到断言失败曾可能返回成功退出码。[字节码仿真说明](https://neosyn.io/docs/bytecode-sim)也列出时钟和外部任务的限制。Xumi 回归同时检查退出码、PASS 标志和超时。[厂商主页](https://neosyn.io/)宣传的仿真倍率缺少本次可比条件，不作为选型分数。

### HDLAgent 与 LiveHD

[HDLAgent](https://github.com/masc-ucsc/hdlagent)让模型借助 EDA 工具反馈迭代 Verilog、Chisel、PyRTL 和 DSLX。它提供了评估新语言的方法。将“从自然语言写计数器”“根据错误修复非法窄化”“修复 FIFO 丢数”分成三类任务，分别统计首次通过、一次修复后累计通过和失败耗时。不要把静态检查通过算成功能通过。

[LiveHD / Pyrope](https://github.com/masc-ucsc/livehd)采用语言无关的语法表示与硬件图，语言服务器面向编辑器和代理报告语法、名称、类型与位宽问题。它把交互时延当作独立目标。Xumi 可以先测改一处端口和改一处内部表达式的失效范围。在简单的模块级复用足够快时，暂缓更细粒度的缓存。项目列出的延迟目标不等于本仓库已达到的性能。

## 独立语言与高速后端

### Veryl

[语言特性](https://doc.veryl-lang.org/book/02_features.html)和[泛型规则](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)提供独立语法、类型与模块参数、派生常量及可读的 SystemVerilog 输出。[原生仿真](https://doc.veryl-lang.org/book/06_development_environment/07_simulator.html)提供解释、Cranelift JIT 和外部 C 编译，可发生后端回退。[轻量综合](https://doc.veryl-lang.org/book/06_development_environment/17_synthesizer.html)能导出门与触发器 IR，可用于早期估算。它与指定工艺库下完成映射和时序收敛是不同的验收阶段。

- **两个已记录的缺陷**　[四态比较问题](https://github.com/veryl-lang/veryl/issues/3697)中，两种编译执行路径一同丢失了 X 传播，解释路径保留了它。[参数展开问题](https://github.com/veryl-lang/veryl/pull/3664)中，父级未完全求值的表达式可能在子级作用域错误重算。两项可追溯到 [v0.23.0 修复记录](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0)。
- **Xumi 验收**　把未知值送入相等比较，独立核对四态结果。把同名不同值参数跨三层转发，比较默认与显式实参、增量与干净构建。增加深 FIFO 时分别综合“清空全数组”和“只复位控制状态”，检查 RAM 推断和复位后无效数据屏蔽。Veryl 的综合器明确记录了数组复位导致 RAM 推断失败的条件。

### Spade

[Spade](https://spade-lang.org/)用表达式描述硬件，支持[类型级整数](https://docs.spade-lang.org/type_level_ops.html)、显式寄存器和带延迟分析的流水线。[官方 Blinky](https://docs.spade-lang.org/blinky_hw.html)展示了保留进位后需要处理截断。[测试流程](https://docs.spade-lang.org/simulation.html)连接外部仿真器并支持波形类型还原。

- **借鉴**　保持 `+&` 和 `+%` 可区分，波形中能由信号找回原始类型、源位置与实例。把两级流水线首尾的有效位与数据延迟作为同一个接口契约。
- **避坑**　[动态流水线文档](https://docs.spade-lang.org/reference/dynamic_pipelines.html)提示条件级与嵌套流水线组合的正确性风险。[0.21.0 的存储器设计说明](https://blog.spade-lang.org/v0-21-0/)解释了全状态更新模型在局部写存储器上的代价。Xumi 的 `next` 先限于寄存器。RAM 需要独立的读写端口、延迟与读写冲突规则。

### Google XLS / DSLX

[参数化类型系统](https://google.github.io/xls/dslx_type_system/)区分显式、推断和默认参数。具体实例通过检查，不能推出任意宽度都成立。[IR 执行](https://google.github.io/xls/ir_jit/)可走 LLVM JIT 或预编译。[差分模糊测试](https://google.github.io/xls/fuzzer/)对照 DSLX、优化前后 IR 和可选 RTL，保存可重放的失败样例并尝试缩减。[网表等价验证](https://google.github.io/xls/solvers/)还涉及外部综合与单元库。

- **借鉴**　让工具在失败时保留精确源码、实参、种子、选项与预期。用 1 位、非二次幂、超过 64 位三类实参核对位宽。对参数化顶层直接比较“使用默认值”和“显式传入同值”，参考[真实的顶层参数需求](https://github.com/google/xls/issues/2527)。
- **避坑**　[Proc 教程](https://google.github.io/xls/tutorials/what_is_a_proc/)指出高层通道可按无限深队列建模，而有限 RTL 可能因反压发生阻塞甚至死锁。Xumi 的逐拍接口先保持延迟可见。若将来提供自动调度，除数据值外还要验证在有限缓冲和下游恢复就绪后能持续推进。

### pyCircuit

[主分支](https://github.com/PTO-ISA/pyCircuit)借用 Python 语法，[MLIR 编译流程](https://github.com/PTO-ISA/pyCircuit/blob/main/docs/architecture/compiler-pipeline.md)按阶段检查状态和端口，常规 C++ 模型与 Verilog 输出消费同一份通过验证的硬件表示。[分层测试说明](https://github.com/PTO-ISA/pyCircuit/blob/main/docs/development/testing-and-gates.md)保留外部参考。此处描述主分支，避免与不同版本的发布包混用。

- **借鉴**　按源单元发布接口与依赖，分开计量语义检查、模型构建和模型执行。把“生成的 RTL 是什么”和“仿真器实际执行了什么”追踪到同一份已检查硬件。
- **避坑**　[时钟模型示例](https://github.com/PTO-ISA/pyCircuit/blob/main/docs/development/clocked-model-execution.md)对折叠空闲周期设置了严格条件，新增可观测计时器后可能无法跳过任何周期。[已知限制](https://github.com/PTO-ISA/pyCircuit/blob/main/docs/development/known-limitations.md)还列出部分观测接口的位宽和四态问题。Blink 即使输出暂时不变，内部相位也在推进。验证跳拍时应在下一次翻转前插入一次复位，核对新相位和后续全部翻转点。

## 本轮如何应用

| 外部经验 | 本轮可检查的证据 | 仍待后续验证 |
| --- | --- | --- |
| 编译器和多个后端可能一起出错 | [独立输入与参考输出](../experiments/syntax/check.py)和[跨方案等价检查](../experiments/syntax/equivalence.py)分开运行 | 原生仿真、随机差分、反例自动缩减 |
| 握手需要在交易发生时核对 | [缓冲参考模型](../experiments/syntax/cases_flow.py)在边沿前后都核对载荷，覆盖阻塞与满时替换 | 多级串联及循环反压下的有界进展 |
| 简短描述可能生成更多硬件 | 用同一 Yosys 流程对照每个样例的通用单元和触发器数量 | 在同一库和时钟约束下做技术映射、时序与功耗对照 |
| 快速纠错的证据需要固定任务 | [语法实验计划](syntax-plan.md)先固定样例和负例，检查退出状态、错误位置与检测阶段 | 盲测不同模型、任务首轮通过率和一次修复后的累计通过率 |
