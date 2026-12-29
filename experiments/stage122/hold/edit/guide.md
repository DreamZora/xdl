两种写法使用同一题面和语法说明。只实现分配给你的那一种。语句不带分号。在 sync 内、reg 之后和 next 之前放 let、inst 或 for。输入和旧寄存器可读，输出或 next 值不能回读。

- uint[W] 上按位与、异或分别用 &、^；取反可与同宽全 1 异或，全 1 可写 ((offers & 0) -% 1)。定宽回绕加减为 +%、-%。逻辑非 ! 仅限 bit。比较得到 bit，bit 之间用 &、|，三元选择 cond ? a : b 要求两分支同类型。无宽度常量要有类型上下文，如 let flag: uint[2] = cond ? 1 : 0。
- bit_at(x, i) 按常量编号取一位 bit。as_uint(s) 将 sint 等宽重解为 uint；s < 0 按补码比较。$uint_bits(n) 是无符号表示非负最大值 n 所需的位数，至少 1。
- for i in W { ... } 展开 i=0 到 W-1。可用静态 if i == 0 { let x[i] = ... } else { let x[i] = ... }，在第二个分支用 x[i - 1] 取得上一级；循环外取 x[W - 1]。可用 let x[i]: uint[$uint_bits(W)] = ... 声明元素位宽，i 和 W - 1 - i 均可用于静态索引及常量赋值。
- inline 写法：仅用本模块的组合表达式和静态展开，不导入任何库。
- trial 写法：在 module 前用两行分别写 import trial.coding 与 import trial.numeric，必须用以下三个无状态组合模块。语法如 inst a = coding.pop_count[W = W](data_in = u)，输入 u 为 uint[W]，置位数为 a.count (uint[$uint_bits(W)])。inst b = coding.priority_encoder[W = W](data_in = u) 输出 b.index (uint[$uint_bits(W - 1)]，最低置位编号，全零时 0)、b.valid (bit，非全零)。inst c = numeric.magnitude[W = W](data_in = s) 输入 s 为 sint[W]，绝对值为 c.magnitude (uint[W])，负数标志为 c.negative (bit)。
