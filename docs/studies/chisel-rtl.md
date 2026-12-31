# 从 Chisel 到 CIRCT，如何让生成的 RTL 还能认出原电路

2026-12-23 查阅 Chisel v7.17.0、CIRCT `3112d2c4` 和使用者的复现。以下区分上游历史现象与 Xumi 验收建议。未重跑 Chisel 工具链。

## 名字为什么会变

[Chisel 命名说明](https://www.chisel-lang.org/docs/explanations/naming)记载，早期反射和 `@chiselName` 宏无法可靠捕获信号名。3.4 引入 Scala 编译器插件，在声明时记录名称，再用前缀表示生成上下文。[命名手册](https://www.chisel-lang.org/docs/cookbooks/naming)仍给出了循环、函数和条件中的中间量退化为 `_T` 的情形，建议在这些位置手工指定前缀。v7.17.0 的[名称分配器](https://github.com/chipsalliance/chisel/blob/v7.17.0/core/src/main/scala/chisel3/internal/Builder.scala#L31-L96)对冲突名追加递增编号。若一批对象争用同一候选名，改变先后次序就可能改变编号。

[Chisel #5430](https://github.com/chipsalliance/chisel/issues/5430) 中，报告者在 Chisel `7.13.0+23-b2a0e030-SNAPSHOT`、firtool 1.151.0 上把一组端口从 Bundle 改为对象包装。两份 RTL 输出端口都叫 `io_b`，驱动它的寄存器却分别是 `io_b_REG` 和 `b_REG`。讨论指出，连接处推导的名字只拿到局部名称，包装层的前缀已离开作用域。这个例子说明，靠输出最后一刻拼接上下文很容易丢失结构。

**Xumi 可验收的要求。** 解析时保留显式声明名、实例和字段路径。需要临时线时使用受驱动对象及其作用，例如计数器的进位、队列的写指针同步首级。重名只在冲突范围内消解。插入一个无关表达式、交换两个独立实例的声明、改变编译并行度后，既有对象在 `.v` 和 `.sv` 中都应保持可识别的原名。保留字或非法字符的转换要能查回原文。

## 为什么有文件和行号还不够

[Chisel 的源位置说明](https://www.chisel-lang.org/docs/explanations/source-locators)展示了把相对路径和行列号写入 Verilog 行尾注释的做法。默认路径相对 JVM 的启动目录，项目根可配置。[源码](https://github.com/chipsalliance/chisel/blob/v7.17.0/core/src/main/scala/chisel3/experimental/SourceInfo.scala#L19-L51)显式区分无来源、无列号与完整位置。CIRCT 导出器还会[拆开合并位置并去重](https://github.com/llvm/circt/blob/3112d2c48d5603a6e7d111d9cc506ed15a11606a/lib/Conversion/ExportVerilog/ExportVerilog.cpp#L480-L499)，[同时输出被调处和调用处](https://github.com/llvm/circt/blob/3112d2c48d5603a6e7d111d9cc506ed15a11606a/lib/Conversion/ExportVerilog/ExportVerilog.cpp#L556-L562)。

[Tywaves 作者在 #4015 的反馈](https://github.com/chipsalliance/chisel/issues/4015)尤其值得借鉴。2024 年的波形查看器原型尝试按变量名和源码位置关联多份 IR。同一模块实例化多次后，各实例内部信号来自同一行，这种关联就无法区分它们。这是查看器原型的局限，不能据此认定 Chisel 生成了错误电路。

在 [Pair](../../examples/hierarchy/Pair.xum) 的默认配置中，`Pair.narrow.counter.count` 和 `Pair.wide.counter.count` 都来自 [Counter 第 5 行](../../examples/counter/next.xum#L5)，更新也都来自[第 7 行](../../examples/counter/next.xum#L7)。建议验收以下行为。

- 寄存器声明标定义行，非复位赋值标更新行，实例标调用行。用项目根下相对路径区分同名文件。把工程换一个绝对目录再编译，输出应一致。
- 查询一条波形或时序路径时，能看到完整实例链、实参和原始声明。再让两实例使用相同宽度，核对共享模块定义仍对应两份独立状态。内联、合并或优化删除时保存来源集合及转换原因。
- [CIRCT 的 Verilator 兼容说明](https://circt.llvm.org/docs/VerilogGeneration/)指出，以 `verilator` 开头的裸路径可能被误读为工具指令。位置注释应有固定前缀并转义换行，测试含空格、同名和特殊前缀的路径。删去注释后仍应得到相同电路。

## 是否为便于观察而保留每条线

[CIRCT 的 FIRRTL 设计记录](https://circt.llvm.org/docs/Dialects/FIRRTL/RationaleFIRRTL/#name-preservation-modes)介绍了保留所有值、保留有意义的命名值和允许优化删除的三种策略。历史上为保名额外插入的观察线可能阻止移除端口，影响物理边界与覆盖率。调试和发布模式曾难以用同一种子复现问题，后来加入寄存器随机化一致性保证。

Xumi 应分开测试源码注释、可逆名称映射和显式保留硬件。前两者不能隐式增加端口或施加 `dont_touch`。若用户确实要求某个内部状态可探测，要报告观察点是否仍在、代价和工具证据。对同一份失败激励，比较两种 RTL 与优化前后的首个失配实例、事件和值。
