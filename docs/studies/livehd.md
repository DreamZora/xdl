# LiveHD / Pyrope 如何缩短一次硬件修改的反馈时间

对 Xumi 最有价值的经验是分开判断三种复用。**旧硬件图仍然有效、仿真代码可以重用、旧仿真状态仍能到达**，各自需要不同证据。以下依据作者论文、手册和公开源码，未在本机复测 LiveHD。

## 从多语言前端到硬件图

Pyrope 是独立 HDL，LiveHD 是编译与验证基础设施。[架构说明](https://masc-ucsc.github.io/docs/livehd/00-intro/)区分保留控制流的语言无关语法树 LNAST，以及表示层次、逻辑和连接的硬件图 LGraph。Pyrope 和经 slang 读取的 SystemVerilog 可接入该框架。图上能共享常量传播和位宽分析，但仍需验证各前端对相同电路的翻译。[CC 2023 论文](https://raw.githubusercontent.com/masc-ucsc/livehd/412edb0d982c221dae277ba7011431035ae9f466/docs/papers/livehd_cc23.pdf)还评估了 CHIRRTL 原型。[仓库说明](https://github.com/masc-ucsc/livehd/blob/412edb0d982c221dae277ba7011431035ae9f466/README.md)已将旧 Chisel 支持列为弃用。论文中的多线程展开加速不能直接推算今天的增量反馈时间。

## 端口没变也要重编的反例

[编译驱动](https://github.com/masc-ucsc/livehd/blob/412edb0d982c221dae277ba7011431035ae9f466/lhd/lhd_kernel_compile.cpp#L2613-L2640)区分完整恢复、部分复用和重新生成。[缓存实现](https://github.com/masc-ucsc/livehd/blob/412edb0d982c221dae277ba7011431035ae9f466/lhd/lhd_compile_cache.cpp#L758-L788)记录了一个已复现的错误。导入方会在编译期内联或求值导出的方法。早期方案计算接口摘要时忽略方法体，导致仅修改实现后，调用者在热构建中继续使用旧逻辑。该修订保守地把函数体纳入摘要。另外，调用端新增清零连接也可能改变被调用模块的隐含端口，失效需要沿调用关系向下传播。

## 编译产物与运行状态

[ISPASS 2020 的 LiveSim 实验](https://raw.githubusercontent.com/masc-ucsc/livehd/412edb0d982c221dae277ba7011431035ae9f466/docs/papers/LiveSim_ISPASS20.pdf)对 PGAS 多核设计中的单流水级修复做热替换。图 8 报告的反馈时间低于两秒，测例最大为 256 核。原型从检查点快速给出暂定结果，再并行重放更早的区段。如果修改早已影响状态，就要更新结果。这个数字仅适用于该实验。论文还发现，复用同一模块的仿真代码能缓解大量重复实例带来的指令缓存压力。表 VII 中单核设计的稳态吞吐落后于当时的 Verilator，扩大到十六核时领先。只测一个小电路会遗漏这个变化。

[公开仿真驱动](https://github.com/masc-ucsc/livehd/blob/412edb0d982c221dae277ba7011431035ae9f466/lhd/lhd_kernel_sim.cpp#L518-L572)分别保存被测电路与测试程序的状态，短运行可能没有检查点。[增量复用说明](https://masc-ucsc.github.io/docs/lhd/05-incremental/)对已编译仿真内核另有兼容性要求。仅凭内核命中或寄存器布局相同，无法证明修改后从复位重跑仍会到达该状态。

## 时钟与代理接口

[Pyrope 时钟规则](https://masc-ucsc.github.io/docs/pyrope/04b-attributes/)限制时钟作为普通数据使用。门控时钟关闭时，同步复位必须等到有效边沿才能生效。[验证手册](https://masc-ucsc.github.io/docs/pyrope/09-verification/)把已实现的测试块执行形式限定在单时钟、单线程。代理可以通过[语言服务器](https://github.com/masc-ucsc/livehd/blob/412edb0d982c221dae277ba7011431035ae9f466/README.md#L129-L132)获取位宽等诊断，再用[结构化查询](https://masc-ucsc.github.io/docs/pyrope/09b-simquery/)读取指定信号。查询手册注明每批从第零拍重放，省去完整波形文件仍需支付重放成本。

## Xumi 可执行的验收建议

1. 在支持跨模块调用后，保持接口不变，只改被内联函数的常量。逐项核对热构建与干净构建生成的行为，并记录重新展开的调用方。
2. 将 [Blink](../../examples/blink/next.xum) 半周期从 5 拍改为 6 拍。两版计数器都是 3 位，第 5 拍后的灯态却不同。用新设计从复位重放，对照载入旧检查点的结果，禁止将未经验证的恢复结果标为通过。
3. 在 [FIFO](../../examples/fifo2/next.xum) 满时替换数据，要求一次查询返回边沿前的传输载荷、边沿后的队首和实际重放拍数。分测首次诊断与首条经重放确认的差异。
