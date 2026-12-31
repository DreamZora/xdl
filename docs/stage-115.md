# 第 115 阶段　把具名载荷传给通用模块

**保持槽只关心何时采样，不应再次声明调用方的记录。** 把记录或枚举名传给 `T: type`，可以让同一个模块保存不同的数据，仍由编译器拒绝同宽异型的错接。类型是显式实例实参，不能用同目录文件、导入的声明或裸位宽替代。

```xumi
module hold[T: type](in clk: clock, in rst: bit, in enable: bit,
                     in d: T, out q: T) {
    sync rising(clk) reset high(rst) {
        reg saved: T = T.zero
        next saved = enable ? d : saved
        drive q = saved
    }
}
```

调用方定义具体布局。下面的 `Sample` 只写一次。保存时不做打包转换；即使补码字段改宽，也不必同步编辑 `hold`。

```xumi
module recorder(in clk: clock, in rst: bit, in update: bit,
                in sample: Sample, out negative: bit) {
    struct Sample { valid: bit, delta: sint[7] }
    sync rising(clk) reset high(rst) {
        inst row = hold[T = Sample](clk = clk, rst = rst, enable = update, d = sample)
        drive negative = row.q.valid & (row.q.delta < 0)
    }
}
```

把两段分别保存成 `hold.xum` 和 `recorder.xum`，执行：

```sh
xumi recorder.xum --lib hold.xum --sim - <<'JSON'
{"inputs":{"rst":1,"update":0,"sample":0},"expect":{"negative":0}}
{"inputs":{"rst":0,"update":1,"sample":255},"expect":{"negative":1}}
{"inputs":{"rst":0,"update":0,"sample":128},"expect":{"negative":1}}
{"inputs":{"rst":0,"update":1,"sample":128},"expect":{"negative":0}}
JSON
```

这里总共 8 个寄存器位，无直通。上升沿同步高复位优先，随后只在 `update` 为真时整字覆盖。255 是有效位加七位补码 −1；128 是有效位加零。类型参数本身不增加状态和周期。

## 类型参数的边界

**开发版已扩展实参范围。** 上面的保持槽仍可直接使用，也能例化为 `hold[T = sint[7]]`。每个实例可绑定多个独立的类型形参，例如 `[Tag: type(struct), Value: type(word)]`。约束只检查类别，不开放字段或算术。参见[基础字和多个形参](stage-131-types.md)、[数组元素](stage-130.md)和[方向接口字段](stage-125.md)。

下列规则记录第 115 阶段候选 `6a65ef8e`，用于复跑当时的对照：

- 当时 Rust 默认构建随 `named-data` 支持一个显式具名类型参数，可与正整数参数并用，派生常量仍须排在最后。不给默认值；独立顶层不能通过 `-P` 补传类型。类型实际值来自调用模块的声明或已经绑定的类型形参。例化层次可继续写 `choose[T = T]`。
- `T` 可以用作端口、局部绑定和寄存器的类型。用 `T.zero` 表示全零位型，枚举对应第一个成员。它不是默认有效性标记。可整字选择、比较相等、用 `$packed_width(T)` 查询布局宽度或显式 `pack(x)` 得到原始位串。不能在通用模块内读出未知字段、凭成员名构造 `T` 或假设它必定是枚举。具名数组也可作为整体载荷传递，只有在了解形状的调用方才能按坐标取值或检查下标。
- 第 115 阶段不接受直接传入基础字。方向接口本身仍不能充当载荷。纯字宽变化沿用数值参数；需要保留具体字段时用具名记录。类型参数不引入任何隐式声明。已显式打包的位串失去身份，同类型不同来源仍需依据实际接线和事务检查。
- 一份定义按数值实参及实际载荷的完整布局特化。名称中包含形参、实参名和布局短标记；不要从标记反推布局或用它作为跨工具版本的身份。重用前还会核对布局相等。查看 `--emit ir` 中每个定义及其签名上的 `type_parameters`，核对实际嵌套字段、位序和枚举编码。没有类型实参的原有工程不新增该字段。

## 修改成本和回归

[公开工程](stage-115-public.md)的测量值与命令分配使用同一对保持槽、选择器。加宽一个内部字段或修改枚举名都从同步修改三个文件减少到一个。相同载荷的两个槽只展开一个定义，但各自的寄存器能独立停顿。[同宽对照](../tests/payload_types.rs)还从两个调用者显式导入同一个源码库，让同名记录的字段次序相反：应产生两份不同特化。只把一端改成同序后须合并，撤回后又分开，三次均按各自字段的数值核对。

候选 `6a65ef8e` 的[第一轮测试](../tests/payload_types.rs)用 `cargo test --locked --test payload_types` 复跑。第二轮按[公开入口](../experiments/stage115/README.md#运行公开对照)执行。两种写法各 9,222 拍、18,441 个观察时刻，解释与四格式综合前后均通过。两组真实改动的重建范围、面积与组合深度未因少写两份声明而缩小；此处收益是消除必须同步的布局副本。
