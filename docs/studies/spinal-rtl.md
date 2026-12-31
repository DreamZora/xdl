# SpinalHDL 如何让生成的 RTL 找得回源码

**建议把行号写进注释，把信号用途写进名字。** 下面对照用户原帖、维护者回应和 SpinalHDL v1.15.0 的代码。未运行上游，历史案例不代表当前版本仍有相同问题。文末用 Xumi 原型复查了两个输出器的差异。

## 为什么在信号名里放行号会影响调试

[SpinalHDL #575](https://github.com/SpinalHDL/SpinalHDL/issues/575) 中，协作者 jijingg 给出两个相邻地址的写译码。条件被拆成 `when_play_l502` 和 `when_play_l505`，读者要在声明、赋值和时序块之间跳转。提问者认可波形里有独立条件线的价值，也指出大寄存器表会让这种跳转频繁发生。维护者 Dolu1990 另指出，仅移动 Scala 源码就会使生成的名字变化。2022 年的讨论中给出了关闭按文件命名、启用条件内联的组合。

v1.15.0 中这两项与行注释分别控制。

| 入口及默认值 | 实际作用 |
| --- | --- |
| [`nameWhenByFile = true`](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/Spinal.scala#L191-L195) | [when](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/when.scala#L78-L84) 给符合条件的表达式建议含文件符号与行号的可移除名字。最终输出还受其他命名和优化影响 |
| `inlineConditionalExpression = false` | [输出器](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/ComponentEmitter.scala#L383-L387)会将重复使用的条件加入需要拆出的表达式集合。打开内联可跳过这一步，长表达式仍有其他拆分规则 |
| `genLineComments = false` | 可用 [`withLineComment`](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/Spinal.scala#L286-L293) 开启。[赋值语句](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/Statement.scala#L318-L325)保存文件名与行号，[连续赋值](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/ComponentEmitterVerilog.scala#L697-L708)和[过程赋值](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/ComponentEmitterVerilog.scala#L768-L777)可以在行尾打印 |

一处容易漏掉的路径是[拆出的中间表达式](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/ComponentEmitterVerilog.scala#L203-L230)。输出器按目标、条件或存储器端口分配局部名，第 229 行直接写出部分表达式的 `assign`，没有调用上述位置输出函数。Xumi 若只给最终寄存器赋值加注释，工具报在中间连线上时仍然难查。

## 波形分组、名字冲突和定义复用

- **前缀要有范围。** [官方命名说明](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/naming.html)展示了由 `Area` 和 `Composite` 形成局部前缀的办法。[#1512](https://github.com/SpinalHDL/SpinalHDL/issues/1512) 的 EthernetDecoder 设计中，嵌套结构让部分信号多出隐式 `toplevel_` 前缀，用户难以在波形查看器里一次选中同组信号。[#1517](https://github.com/SpinalHDL/SpinalHDL/pull/1517) 于 2024 年合并，[v1.15.0 的路径计算](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/Trait.scala#L237-L255)会去掉路径首部的顶层组件。
- **后缀要能解释。** [#1704](https://github.com/SpinalHDL/SpinalHDL/issues/1704) 中用户困惑于端口 `end_1`，同例还出现输出 `cnt` 和寄存器 `cnt_1`。前者涉及 Verilog 保留字，后者有同名对象。[命名阶段](https://github.com/SpinalHDL/SpinalHDL/blob/v1.15.0/core/src/main/scala/spinal/core/internals/Phase.scala#L94-L99)预留三种目标语言的关键字。Xumi 应让用户能查询原名、实际名及转义或消歧理由。
- **实例接线与模块定义分离。** [#1416](https://github.com/SpinalHDL/SpinalHDL/issues/1416) 报告多钟设计中同类组件因端口名字随外层时钟变化而生成冗余文件。这里采纳该案例作为测试输入，未确认其影响范围。Xumi 复用定义时应依据接口和硬件语义，实例的实际时钟连接、调用位置各自保留。

## 给 Xumi 的回归

在仓库根运行以下命令。以修订 `1d38a293a158` 的 [ShiftIn](../../examples/shift/next.xum) 为基线，`.v` 中有一条 `xumi$width$0` 中间线，`.sv` 在寄存器赋值里直接用位宽转换。

```sh
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit v
python3 -m experiments.syntax examples/shift/next.xum -P W=1 --emit sv
```

1. 两种写法都要能追到第 7 行的 `next history`。中间线亦须标出来源。寄存器声明与复位值对应第 5 行，触发条件对应第 4 行。
2. 在第 7 行前加两行普通注释。对应的 RTL 位置应更新到第 9 行，公共名、内部线名和逻辑保持稳定。比较缓存命中和干净构建，特别检查旧行号是否残留。
3. 用 [Pair](../../examples/hierarchy/Pair.xum) 的 `narrow` 与 `wide` 验证波形可按局部实例名分组。再让两者使用相同参数，要求共用相同定义，依然能分别定位两个调用点、接线与状态。完整层次可由映射恢复，避免把祖先路径反复拼进局部名字。
