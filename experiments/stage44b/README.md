# 44b　Rust 展开器最小回归

用 Rust 1.99.0 对 `2298f53` 默认构建运行。复现输入为 [Condition.xdl](Condition.xdl)，按[现有条件类型规则](../../docs/syntax.md#首轮三种方案的公共语法)，外层条件必须是 `bit`，与输出 `uint[3]` 的宽度无关。

```sh
target/p44b/baseline experiments/stage44b/Condition.xdl --emit ir
```

| 第二行的条件 | 原展开器 | 判据 |
|---|---|---|
| `(s ? 1 : 0)` | 第 18 列 `?` 报 `E_TYPE` | 条件取一位，`s=0` 得 2，`s=1` 得 7 |
| `(s ? 2 : 0)` | 同上 | 第 20 列 `2` 应报 `E_RANGE` |
| `!(s ? 1 : 0)` | 编译成功 | 取反之前与首例的内层条件同型 |

旧错误信息为 `cannot infer width of two untyped operands of '?'`。同一选择用作取反输入时，原编译器能正确传入 `bit`。不能把三位输出宽度传给条件，也不能由比较结果反推两个常量操作数的宽度。
