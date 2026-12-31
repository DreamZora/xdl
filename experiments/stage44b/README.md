# 44b　Rust 展开器最小回归

按[复测命令](../../docs/stage-44b.md#从仓库根复测)构建基线。用 Rust 1.99.0 对 `2298f53` 默认构建运行。复现输入为 [Condition.xum](Condition.xum)，按[现有条件类型规则](../../docs/syntax.md#首轮三种方案的公共语法)，外层条件必须是 `bit`，与输出 `uint[3]` 的宽度无关。

```sh
target/p44b/old/release/xumi experiments/stage44b/Condition.xum --emit ir
```

| 第二行的条件 | 原展开器 | 判据 |
|---|---|---|
| `(s ? 1 : 0)` | 第 18 列 `?` 报 `E_TYPE` | 条件取一位，`s=0` 得 2，`s=1` 得 7 |
| `(s ? 2 : 0)` | 同上 | 第 20 列 `2` 应报 `E_RANGE` |
| `!(s ? 1 : 0)` | 编译成功 | 取反之前与首例的内层条件同型 |

旧错误信息为 `cannot infer width of two untyped operands of '?'`。同一选择用作取反输入时，原编译器能正确传入 `bit`。不能把三位输出宽度传给条件，也不能由比较结果反推两个常量操作数的宽度。

## 展开期硬件引用

同一构建再运行以下两条命令。两者必须拒绝，原因是运行期输入不能充当实例参数或整型宽度。更换时钟域不能改变常量性。

```sh
target/p44b/old/release/xumi experiments/stage44b/Parent.xum --lib experiments/stage44b/Leaf.xum --emit ir
target/p44b/old/release/xumi experiments/stage44b/ClockWidth.xum --emit ir
```

- [Parent](Parent.xum) 在同步块内把 `1 + n` 传给 [Leaf](Leaf.xum)。`n` 就在该域内，原版却在第 3 行第 29 列的 `+` 上报 `E_CONST`，详情为 `n belongs to default, accessed from outside sync`。应指向第 31 列的 `n`，保留 `Parent.u` 和 `W`。
- [ClockWidth](ClockWidth.xum) 的 `reg count:uint[n]` 原报 `E_CDC`，将输入的 `@up` 改成 `@down` 就变为 `E_CONST`。两种声明均应在第 6 行第 24 列拒绝非展开期常量。另以真实数据跨域验证 `E_CDC` 不受影响。
