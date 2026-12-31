# 第 91 阶段　从其他 HDL 和硬件库看完整性

对照的是公开语言和组件合同。Xumi 的证据来自[发行程序与工程试验](../stage-91.md)。外部文档采用列出的版本或网页当前内容，未运行外部项目，也未把外部组件数、时钟频率或编译耗时作为横向排名。

## 语言边界

| 问题 | 可借鉴的机制与容易误用的地方 | Xumi 现状和取舍 |
| --- | --- | --- |
| 如何共享声明 | Veryl 的[导入与导出](https://doc.veryl-lang.org/book/05_language_reference/06_declaration/12_import_export.html)支持选择包成员、枚举成员和工程级函数。[泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)还要求考虑实参在定义处的可见性。能写出限定名并不能消除特化作用域问题 | [实测](../stage-91-composition.md)能导出参数化模块，记录及局部函数不能独立导出。先对比局部声明、普通包装模块和显式共享声明的维护成本。若试验限定类型名，须使私有性、别名、同名不同库、循环依赖和增量失效各有反例。仍由构建方指定根 |
| 如何描述数据和方向 | Amaranth 0.5 的[数据布局](https://amaranth-lang.org/docs/amaranth/v0.5.0/stdlib/data.html)与[接口签名及翻转](https://amaranth-lang.org/docs/amaranth/v0.5.0/stdlib/wiring.html)分别定义位排列和连接方向 | Xumi 的记录和方向接口已有各自语义。先用[同宽错接](../stage-91-composition.md)核对各端点的来源、方向和驱动。若试验整组连接，必须保留逐字段展开结果、例外接线和首个冲突位置。组名无法保证信号的行为正确 |
| 结果如何定宽及解释符号 | [Chisel 位宽推断](https://www.chisel-lang.org/docs/explanations/width-inference)说明未指定宽度会受连接影响，并建议标注端口与寄存器。[Amaranth 0.5 的位宽与符号规则](https://amaranth-lang.org/docs/amaranth/v0.5.0/guide.html)将符号纳入值的属性，参与扩展和混合运算 | [补码全积](../stage-91-types.md)的位型正确，但后续比较按 uint。保留显式全积和收窄。先对照符号位判断与 [XSignedOrder](../../experiments/stdlib/std/XSignedOrder.xum)。引入有符号类型之前，需给出混合比较、拼接、切片、字面量和跨端口转换的一致规则与实际误用证据 |

## 标准库边界

| 问题 | 上游的重要区别 | 对照和采用条件 |
| --- | --- | --- |
| 握手是否就意味着停顿时载荷保持 | [Chisel 的 DecoupledIO 与 IrrevocableIO](https://www.chisel-lang.org/docs/explanations/interfaces-and-connections)给出不同约定。后者对停顿载荷和接收端的 ready 有额外要求，接口本身不会自动检查。[SpinalHDL Stream](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/stream.html)要求已声明的 valid 持续到确认，载荷是否可以改变还取决于接收方 | 分开记录谁承诺保持、谁可以撤回、如何复位和何时采样。已有 [Stream 观察器](../../xumi_tools/observe/temporal.py)可检查寄存输出在停顿时的保持及复位取消。不能把这一策略套在每个有同名引脚的输入上 |
| 加一级寄存器有什么代价 | [SpinalHDL 的流水选项](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/stream.html)区分切断前向和反向路径，halfPipe 还有带宽代价 | [同引脚比较](../stage-91-flow.md)显示 XSkid 和 XStored 都用 9 位状态时，首次交付相差一拍。XCutReady 同时切断三条路径但用 18 位。容量、延迟、吞吐和上下游组合依赖都应出现在接口说明里 |
| 参数值是否等于实际容量和延迟 | [Amaranth 0.5 FIFO](https://amaranth-lang.org/docs/amaranth/v0.5.0/stdlib/fifo.html)的同步缓冲实现增加空转非空时的等待，异步实现默认可能调整深度，可要求精确深度。[OpenTitan 的同步队列实现](https://github.com/lowRISC/opentitan/blob/master/hw/ip/prim/rtl/prim_fifo_sync.sv)分别处理零深度、单槽和多槽，零深度要求允许旁路 | Xumi 不应默默取整或替换深度。要求源参数、实际容量、旁路、读写同拍语义和端口数可核对。若硬件只能实现特定配置，保留硬约束。若只是没有覆盖到，使用[参数提示](../stage-91-parameters.md) |

## 本轮如何取舍

当前收益最大的改动是把参数是否合法和有哪些验证证据分开。两个逻辑相同的补码窄化器，曾因声明的允许参数不同而给出截然不同的可用性结论。只依赖文档，调用者容易漏读。把证据表硬编码进编译器又会绑定某个库的名字。让模块作者就地说明验证范围，工具在实际特化时提醒，保留强制约束与可重放的证据。项目导入、身份、锁与版本管理仍按[现有规则](../logical-libraries.md)处理。
