# 第 121 阶段　用一份常量列表决定布局和实例

给不同通道设置不同宽度或阈值时，把配置放入一份有序列表，位宽、数量、偏移及例化参数都从中读取。列表和下标都在 Rust 前端求值，不需要额外生成脚本，也不能用硬件输入查表。

## 每段边界只维护一次

[完整解包器](../experiments/stage121/unpack_pixel.xum)把 16 位输入从低到高分成若干段，每段独立扩到 8 位。从 RGB565 切换到 ARGB1555，只需把 `[5, 6, 5]` 改成 `[5, 5, 5, 1]`。这里截取其中的实例生成部分：

```xumi
for i in $len(WIDTHS) {
    let field[i] = slice(pixel, $offset(WIDTHS, i + 1) - 1, $offset(WIDTHS, i))
    inst convert[i] = expand8[W = $at(WIDTHS, i)](component = field[i])
}
```

在模块签名中写 `const WIDTHS = [5, 6, 5]`，输入类型为 `uint[$sum(WIDTHS)]`，输出为 `uint[8 * $len(WIDTHS)]`。[旧写法](../experiments/stage121/explicit/unpack_pixel.xum)需要同时调整分量数和分段边界函数。现在改动仍限一个文件，但不再手工同步两条规则。两种配置的全部输出在综合后都是直接接线，已逐位核对输入来源。

| 操作 | 结果 | 约束 |
| --- | --- | --- |
| `$len(WIDTHS)` | 3 | 按元素个数计，重复值不合并 |
| `$at(WIDTHS, i)` | 依次为 5、6、5 | 下标从 0 起，必须小于长度 |
| `$offset(WIDTHS, i)` | 依次为 0、5、11、16 | 前 i 项的和，允许 i 等于长度 |
| `$sum(WIDTHS)` | 16 | 全部元素之和，即最后一个边界 |

## 哪些列表合法

- 元素为非负整数表达式，允许引用前面的参数、派生值、其他列表的查询结果和[编译期函数](compile-time.md)。列表非空且一维。允许零值；用于硬件宽度或正整数参数时仍要满足对应约束。
- 只有模块签名的派生 `const` 和模块体的 `const` 能声明列表。签名项用于端口，不可由调用者覆盖；体内项不可直接参与普通端口声明。列表不能作为标量传递。闭合的 `const fn` 只接受显式标量实参，需先查询再传入。
- 在声明处逐项求值，即使某个元素未被读取，非法除法也会报错。静态 `if` 仍只展开选中的分支。直接越界报 `E_RANGE`，作为子实例参数时按原接口报 `E_CONST` 并保留下标位置和实例。硬件输入不能成为下标；需要运行时选择时用 [`std.coding.mux`](../stdlib/README.md#按编号选择一路)。
- 单列表最多 65,536 项；逐项求值和计算前缀和沿用[单个值、特化和工程的求值限额](compile-time.md#成本诊断与兼容)。[实现](../src/elab/lists.rs)只计算已经用到的前缀，每个特化独立缓存，各偏移按顺序查询时不用重复扫描。不会在硬件中分配 ROM 或增加时钟周期。

## 反例和复查

[另一项工程](../experiments/stage121/keys.xum)为每个按键配置连续采样次数。用 `[3, 8, 2, 8]` 切换到 `[3, 5, 2, 8, 5]`，只重建顶层和阈值 5 的特化，两个阈值 5 实例各有自己的状态。若把下标 `i` 错写为 `i + 1`，原函数的末支兜底使第四路仍能编译，第 3 拍才看到 2 而非 4；列表在展开 `keys.key$gen$3` 时就拒绝下标 4。交换两项仍可能合法，两工程分别在第 2 组和第 4 拍靠独立预期检出错序。

候选 `c3fddae3`，公开工程 `edd72e31`。以 `90e451d3` 的标量写法为对照，两种写法各验 1,516 组样本，四格式综合前后共 64 次回放；同配置的逻辑、状态和深度一致。四键到五键分别为 45、58 个组合单元和 13、17 位状态，均为 5 级。调用、依赖与改动记录见[公开复测](../experiments/stage121/README.md)和[逐项结果](../experiments/stage121/results.json)。这些是通用综合结果，不代表器件时序。独立迁移按[预登记任务](../experiments/engineering/README.md)另行验收。

从仓库根运行：

```sh
cargo test --locked --test const_lists --test const_functions --test packed_width --test static_generate
cargo build --release --locked --bin xumi
python3 -m experiments.stage121 --compiler target/release/xumi
```
