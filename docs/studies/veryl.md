# Veryl 如何在快速迭代中保留硬件语义

以 [Veryl v0.23.0](https://github.com/veryl-lang/veryl/releases/tag/v0.23.0) 的源码、合并记录和回归测试为依据，用在线手册补充使用方式。这里没有运行 Veryl 或测量其速度。Xumi 可以借鉴它在每次修改后追踪信号归属、复用分析结果和定位原始表达式的方法。

## 时钟域是接口的一部分

Veryl 的[时钟和复位类型](https://doc.veryl-lang.org/book/05_language_reference/03_data_type/04_clock_reset.html)允许用构建配置指定有效边沿、复位极性和同步性，也可在源码中显式固定。默认时钟与复位可以分属不同域，在实际使用它们的 `always_ff` 处检查组合。若 Xumi 引入可配置默认值，应在展开结果中显示最终选择，纳入缓存键。复用 [Blink](../../examples/blink/next.xum) 时，单看计数器方程看不出有效沿已被配置改变。

早期行为曾让未标注的输出端口在子模块里推断为具名域，父模块仍把它当作默认域，跨域漏报。[修复 #3798](https://github.com/veryl-lang/veryl/pull/3798) 将公共端口和局部变量分开处理。按[现行规则](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)，未标注的端口固定在默认域。未标注的局部变量可从组合右值或时序块的时钟推断。显式 `'_` 表示默认域，`unsafe (cdc)` 中的组合赋值不把源域推给目的端。豁免检查不能证明同步器正确。Xumi 宜保留[多域接口必须标明归属](../clocking.md)的约束。

更隐蔽的问题是**表达式包装后丢失来源**。[函数回归](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/analyzer/src/tests.rs#L17840-L17893)同时检查返回值和输出参数。[数组回归](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/analyzer/src/tests.rs#L18205-L18231)比较直接引用、按位取反和与常量相与。三种写法都应报告同一次跨域。检查器若只看返回类型和位宽，添加一次恒等变换就可能绕过检查。

## 让缓存命中也能产生正确诊断

[泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)可以约束类型和模块，并用 `gen` 派生实参。实参受泛型声明处的可见性限制。Xumi 应给每个特化实例保留实参来源和展开路径，让代理能从[生成 RTL 的行列映射](https://doc.veryl-lang.org/book/06_development_environment/12_source_map.html)继续找到触发失败的那组参数。

Veryl 的[增量构建](https://doc.veryl-lang.org/book/06_development_environment/01_project_configuration/01_build.html)默认关闭。[驱动源码](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/veryl/src/incremental.rs#L1-L8)按文件恢复分析片段，经上次记录的传递依赖传播失效。[构建测试](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/veryl/src/cmd_build.rs#L840-L902)对照独立目录里的干净输出。[诊断测试](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/veryl/src/cmd_build.rs#L1507-L1598)还检查缓存重放与重新推导的同一警告只出现一次，以及修复后没有旧错误残留。这直接影响 AI 能否判断刚才的修改生效。

## 快速仿真与门级估算的边界

[原生测试](https://doc.veryl-lang.org/book/06_development_environment/07_simulator.html)可解释执行、使用 Cranelift 即时编译或缓存外部 C 编译结果。C 路径可局部回退到 Cranelift。两条路径曾在[四态相等比较](https://github.com/veryl-lang/veryl/issues/3697)上同时出错，解释器保留了未知值。[轻量综合](https://doc.veryl-lang.org/book/06_development_environment/17_synthesizer.html)能用 `--dump-ir` 输出门与触发器。估算没有考虑布局布线和负载电容。Xumi 的报告应分开列出实际执行后端、回退比例、缓存状态和网表映射条件。

门级反馈还应解释存储器为什么没被推断出来。Veryl 的综合器要求动态地址整字写入，把复位分支中写入的数组保留为触发器。扩大[两项 FIFO](../../examples/fifo2/next.xum)时，可让复位只清占用状态，继续在无效时屏蔽输出，并用阻塞和同拍出入测试确认接口行为不变。

## 建议加入 Xumi 的验收用例

1. **域传播。** 将 A 域控制信号直接或经过别名、取反、三元条件送入 B 域。错误应包含两端域名及源位置。把控制信号换回 B 域后应通过。未来支持函数后复用同组用例。
2. **增量诊断。** 对两个位宽不同的加法器实例，仅在一个实例引入窄化。冷查、热查都应恰好报告一次并指向同一实例。修复后错误消失，生成 RTL 与干净构建一致。
3. **四态对照。** 单独测试 [101 检测器](../../examples/detect101/next.xum)的前缀比较。让两位前缀为 `X0`，与二进制 `10` 比较应为未知。换成 `X1` 则确定不等。独立核对四态 RTL 和每个宣称支持四态的执行器，二态执行器单列。
