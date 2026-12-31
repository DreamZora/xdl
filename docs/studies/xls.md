# Google XLS / DSLX 对 Xumi 的启发

**建议先借鉴 XLS 的模块签名和分层验证，保留 Xumi 自己的逐拍语义。** 两边都能写下一状态，但观察时间不同。Xumi 的 `next` 绑定到指定时钟事件，DSLX 的 `proc` 按数据和资源何时可用推进。以下静态核对 [XLS v0.0.0-11549-g6b2aa64ce](https://github.com/google/xls/releases/tag/v0.0.0-11549-g6b2aa64ce) 的实现与测试，并参照在线手册。没有在本机测量 XLS 的性能。

## 从实参到寄存器

[DSLX 类型系统](https://google.github.io/xls/dslx_type_system/)先绑定显式参数，再从输入类型推断，最后计算缺省参数。参数化定义推迟到实例化时检查。例如输入推得宽度为 16，依赖这个宽度的双倍长度才能确定为 32。[普通加法](https://google.github.io/xls/dslx_reference/)的返回类型与操作数相同。给结果接更宽的线无法找回丢掉的进位。Xumi 的 `+&` 需要在执行加法前确定扩展宽度。

[XLS IR 操作表](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/ir/op_list.h#L71-L107)分别表达进程状态读写、通道收发和寄存器读写。[流水调度](https://google.github.io/xls/scheduling/)按依赖与延迟估计安排分级，跨级使用的值需要寄存器。同一个算式若把一条宽总线提前一级计算，就可能多保存一整级数据。应把自动调度限定在调用方明确允许改变延迟的区域。

[模块签名](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/codegen/module_signature.proto#L205-L253)分别记录流水线延迟、可再次启动的间隔、控制和复位方式。这使工具能区分“多少拍后见到结果”和“多少拍能再收一笔”。该版 [Block 接口](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/ir/block.h#L163-L164)暴露一个可选时钟端口。Xumi 的[多域、异步释放及锁存规则](../clocking.md)还需要逐个状态记录触发域，不能从模块级时钟名还原。

## 两个可核查的复位反例

[ValidSignalWithReset](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/codegen/pipeline_generator_test.cc#L783-L878)对高、低有效同步复位分别检查生成 RTL、签名和仿真。复位期间输入有效保持 100 拍，输出有效位仍为零。解除复位后，测试在输出有效时核对三数乘积 24。这能检出复位极性错误，单靠等待有效位却不能证明固定延迟。

[BasicResetAndStall](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/codegen/block_conversion_test.cc#L1908-L1974)在四级流水线上关闭数据路径复位。其预期允许复位期间输出数据继续变化，而有效位保持零。Xumi 的[两级流水线](../../examples/pipeline/next.xum)还明确要求无效时数据端口为零。即使将来省掉内部数据寄存器的复位，也要保留这个端口约定。

## 通道、执行与物理代价

[Proc 教程](https://google.github.io/xls/tutorials/what_is_a_proc/)提醒，高层无限队列可能隐藏有限深度下的死锁。[代码生成选项](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/docs_src/codegen_options.md#L445-L468)区分单项寄存、两项缓冲和带旁路的单项缓冲。[空队列旁路](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/docs_src/codegen_options.md#L501-L509)能缩短首笔延迟，同时引入组合路径。串联模块时还要检查跨层组合环和最长路径。

[XLS JIT](https://google.github.io/xls/ir_jit/)经 LLVM ORC 生成主机代码。[普通调用](https://github.com/google/xls/blob/v0.0.0-11549-g6b2aa64ce/xls/jit/function_jit.cc#L184-L218)还会校验类型、打包参数及解包结果。小电路频繁跨接口调用时，这些工作应单列。[差分测试](https://google.github.io/xls/fuzzer/)可比较 DSLX、优化前后 IR 和 RTL，IR 缩减仅覆盖已成功转成 IR 的故障。[网表等价流程](https://google.github.io/xls/solvers/)使用外部综合结果及单元库，不能据此推断 XLS 已直接输出映射网表。

## Xumi 验收建议

1. **复位与延迟。** 对两级流水线比较全部寄存器复位和只清有效位两种实现。复位时持续送入非零数据，解除后第 k 拍送入唯一标记，第 k+1 拍沿后必须可见。核对无效时输出零，再比较复位扇出、触发器和门数。
2. **有限容量。** 将[两项 FIFO](../../examples/fifo2/next.xum)装满后连续阻塞 16 拍。恢复就绪并停止补入，接下来两个有效沿必须按原序交付两项。沿前查交付值，沿后查队首。另测空时同拍读写，禁止意外直通。
3. **执行成本。** 对 1、17、65 位加法使用同一组边界输入，比较解释、逐次 JIT 调用、批量 JIT 调用及 RTL。分别计编译、传参和计算耗时。把失败源例、实参和首个错误输入一起保存，前端失败时也能重放。
