# 45c　现代 HDL 能力基线与 XDL 缺口

**优先解决三类仍需手工维护的关系。** 一份静态描述能否稳定生成一组电路，一组连接能否保留字段、方向与时钟身份，一条数值表达式能否看出宽度、符号和边界行为。能用现有语言稳定表达、核对的算法和结构先进入库。通用检查、生成与调试先由工具承担。是否引入新语言机制要用显式写法作对照。

## 可核对的外部能力

2026-12-27 复查[相近项目](related-projects.md)和[专题研究](studies/README.md)的上游文档、发布记录与回归用例。独立 RTL 语言选 Veryl、Spade、Arch。DSLX 仅用于数值与验证语义对照，不把 XLS 自动排程当作显式 RTL 时序。下表记录能找到公开接口或测试的能力，没有运行外部编译器或比较速度。Veryl 与 Spade 的在线手册可能跟随开发分支变化。版本对照见 [Veryl v0.23.0](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0) 和 [Arch v0.74.2](https://github.com/arch-hdl-lang/arch-com/releases/tag/v0.74.2)。

| 能力 | 实际提供的机制 | 适用于 XDL 的判据 |
| --- | --- | --- |
| 参数和静态生成 | Veryl 的 [generate](https://doc.veryl-lang.org/book/05_language_reference/06_declaration/09_generate.html) 用具名范围和条件生成声明。Spade 用 [gen if](https://docs.spade-lang.org/metaprogramming.html) 只展开选中的分支，可以配合递归处理数组。Arch 的 [where 回归](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/param_where_constraints.rs) 对照默认值、调用实参和单独编译 | 区分展开条件和硬件选择。给每个展开对象保留源位置、索引、参数和调用实例。失败在错误调用点复现 |
| 数据与端口 | Spade 分别描述[结构体](https://docs.spade-lang.org/types.html)、[枚举和模式匹配](https://docs.spade-lang.org/enums.html)及[逆向信号](https://docs.spade-lang.org/wires.html)。Veryl 的 [interface 和 modport](https://doc.veryl-lang.org/book/05_language_reference/08_interface.html) 按角色定义成组端口 | 分开定义数值的位布局和连线的方向。既查字段宽度，也查方向、端点归属和扁平化后的实际网 |
| 数值 | [DSLX 位运算与移位](https://google.github.io/xls/dslx_reference/#shift-expressions)允许无符号移位量与左操作数不同宽，右移填充由左操作数的符号性决定。[算术结果](https://google.github.io/xls/dslx_reference/#binary-expressions)与操作数同型，要保留额外位时显式扩宽 | 保留 XDL 回绕和扩位的区分。独立约定超宽移位、符号扩展及乘法结果的宽度，避免把某个工程的截位策略设为默认 |
| 复用 | Veryl [泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)覆盖函数、模块和接口。[标准库](https://doc.veryl-lang.org/book/05_language_reference/16_standard_library.html)有专属名字空间。Spade 的 [Swim 依赖](https://docs.spade-lang.org/libraries.html)支持本地路径及固定 Git 修订 | 先查普通 XDL 模块是否足够。相同特化可共享定义，独立状态和依赖身份不能合并。标准库和自定义库应通过同一套规则使用 |
| 时序与有效性 | Spade 的[流水线](https://docs.spade-lang.org/pipelines_hw.html)能诊断值尚需几级才可用。Veryl 有[时钟域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)。Arch 公开了[时钟和复位域检查及历史互相遮蔽的反例](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/cdc-rdc-evidence.md) | 延迟、启动间隔、受阻时的保持和真正交付需要分别观察。复位域豁免不能同时屏蔽跨时钟错误。域检查不能给出器件裕量 |
| 验证与调试 | Veryl 的[集成测试](https://doc.veryl-lang.org/book/05_language_reference/13_integrated_test.html)区分本机、SV 和 cocotb。Spade 的[测试](https://docs.spade-lang.org/simulation.html)能结合 cocotb 和波形。Arch 的[使用说明](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/README.md)列出自动断言。[DSLX QuickCheck](https://google.github.io/xls/dslx_reference/#quickcheck)可从属性生成输入 | 对照触发次数、采样相位、反例、可达性和实际引擎。明确区分随机测试、有限帧证明与不受帧数限制的证明 |
| 编辑和互操作 | Veryl 提供[语言服务器](https://doc.veryl-lang.org/book/06_development_environment/08_language_server.html)并支持[引用外部 SV 名字](https://doc.veryl-lang.org/book/05_language_reference/10_systemverilog_interoperation.html)。后者的可解析性取决于下游实现 | 编辑器和批处理必须解析到同一符号和源码区间。外部 IP 要核对参数、引脚、可执行模型与任务类型。保留无法核实的配置 |
