# 第 130 阶段：按坐标更新数组，保留元素类型

每个坐标都独立生成时，优先用 [`array_collect`](stage-144-public.md)。已有链式更新不必改写：工具会[合并可证明独立的静态写入](stage-144-ir.md)。动态写或有先后依赖时保留下述规则。

当多个来源要改同一个数组时，**先组合出一个新数组，再用一条 `next` 提交**。不同坐标的更新可以同时生效；同址时优先级由表达式顺序说明。

```xumi
module patch[T: type](
    in prior: Bank, in ai: uint[2], in a: T, in bi: uint[2], in b: T,
    out planned: Bank
) {
    array Bank[3]: T
    let after_a = array_set(prior, ai, a)
    drive planned = array_set(after_a, bi, b)
}
```

[寄存器组](../experiments/stage130/public/typed/bank.xum)把 `Slot` 作为 `T` 传入。上面这个模块只产生组合逻辑，第二次写优先。若 `ai=0`、`bi=3`，第零项仍写入 A，其他项保持。若 `ai=bi=0`，该项写入 B。真正保存数据的是调用方的 `next slots = writes.planned`，上升沿同步高复位优先于两次写。[三拍调用和引脚预期](../experiments/stage130/public/README.md)可直接交给 `xumi`。

## 构造、裁切与换轴

数组是定长、紧排的硬件值。实现保留[原有位序](stage-114.md)：右侧维度变化最快，全零坐标在最低位。每个数组仍占一个打包引脚；`Grid(raw)` 从同宽 `uint` 显式构造，`pack(g)` 在边界丢弃布局。数组不自动申请 RAM、时钟或延迟。

```xumi
module view(in a: Cell, in b: Cell, in c: Cell,
            out bottom: Pair, out transposed: Columns) {
    struct Cell { valid: bit, sample: sint[5] }
    array Grid[2,3]: Cell
    array Pair[2]: Cell
    array Columns[3,2]: Cell
    let g = array_of(Grid, a, b, c, c, a, b)
    drive bottom = array_slice(Pair, g, 1, 1)
    drive transposed = array_permute(Columns, g, 1, 0)
}
```

- `array_of(Grid, …)` 依坐标递增接收恰好六项，从低到高为 `[a,b,c,c,a,b]`。每项按元素类型检查，不把同宽位串当作记录。常量元素也可逐项指定寄存器复位值。要任意重排或重复元素，按所需顺序列出 `g[i][j]`。
- `array_slice(Pair,g,1,1)` 从 (1,1) 开始，按目标类型的形状裁取，结果为 `[a,b]`。每个源轴给一个静态起点。若目标维数更少，固定省略的前轴；其余轴保持顺序、步长为 1，各自检查末端。不能跨行补足长度。
- `array_permute(Columns,g,1,0)` 声明输出轴 0 取源轴 1，输出轴 1 取源轴 0。结果从低到高为 `[a,c,b,a,c,b]`。每个轴恰好出现一次，目标各维长度须与换轴后的形状一致。此处和裁切都保留元素类型。
- 元素可以是 `bit`、`uint`、`sint`、本地记录、枚举、具名数组或显式绑定的 `T`。可直接读 `g[i][j].sample`；复杂表达式先绑定到 `let`。泛型模块可用 `where $packed_width(T) <= 32` 限制实际位宽，在本地声明的数组中按坐标存取 T，不获得 T 自身的字段、枚举成员或坐标。签名和 IR 的 `layout.element` 是物理类型，具名元素在 `layout.element_layout` 中另有完整布局。
- 数组最多 16 维、总宽最多 1,048,576 位。嵌套布局沿用 16 层、65,536 字段限制，元素布局只存一份。每个特化中，组合构造的元素数、切片和换轴的连续片段数、更新可达的位置数合计至多 65,536；越限报 `E_LIMIT`。不按动态下标的全部编码展开。

## 更新行为与硬件代价

`array_set(g,r,c,x)` 只改变结果中的 (r,c)，原来的 `g` 仍可供其他表达式读取。全静态更新和静态重排是接线。[动态更新](../src/elab/array/transform.rs)分别译码每个动态轴，再对可能命中的元素在旧值与新值间选择。无隐式写使能、状态或冲突仲裁。仍然禁止给同一寄存器写多条 `next`。

| 坐标情况 | 读取 | 更新 |
| --- | --- | --- |
| 静态且有一轴越界 | 在该坐标报 `E_RANGE` | 同左 |
| 任一动态 `uint` 轴确定越界 | 返回元素的全零位型 | 返回原数组 |
| 地址含未知位 | 按可能的选择结果逐位合并 | 确定不可能命中的元素保持；其余位置保留新旧相同的已知位，分歧位为 X |

例如三项数组 `[1,3,2]`，每项两位。向地址 `0X` 写 3，第二项本来就是 3，结果为 `[X1,11,10]`。地址 `10X` 不可能命中，原值完全保留。多个操作按各自的选择器传递未知位，不追踪不同表达式间未知位的相关性。需要判定坐标是否合法时用 `in_bounds(g,r,c)`；不要靠读回值猜测。枚举元素中的未分配位型用 `enum_valid` 检查。

[普通 Xumi 归约树](../experiments/stage130/README.md)独立于这些语义。试用库 `trial.arrays.sum_tree` 用静态循环和 `+&` 对 N 个无符号字求全精度和。七档 720 组经解释和四格式综合前后复核。3 个 65 位字的例子只经过两层加法，但门级直出组合路径为 72 级，字级 RTLIL 为 27 级；选择输出路径时要检查实际进位结构。

## 为什么将坐标与布局检查放在语言层

[原显式写法](../experiments/stage130/public/plain/patch.xum)也能得到同一电路，但必须同步维护元素宽度、拼接顺序、读出偏移和各模块的解码。基线 `c1bfa25a` 在最小例 `struct Cell { x: bit } array Vec[1]: Cell` 的元素处报 `E_TYPE`，通用库不能让原有数组保留 `Slot` 身份。给 `Slot` 末尾加一位校验位时，显式版修改两份文件后若漏改读偏移，第 2 拍会把 1 读成 2。具名版只改一处声明，原写入模块自动按新类型特化；两版实际存储都从 12 位增加到 15 位。

[预登记](../experiments/through136/README.md)后冻结实现 `e145066f`。按 [F08](language-feedback.md) 的布局问题，建议采用具名元素和按坐标构造、裁切、换轴、更新；归约算法保留在显式接入的试用库，不给特定电路或库名添加编译器规则。

- [最小正反例](../tests/array_updates.rs)：按元素复位、非法枚举值、三维换轴、65 位及过窄下标、未知位进入状态、同宽错型、唯一 `next`、预算和热编辑撤销。复测命令及无 Python 隔离结果见[实验入口](../experiments/stage130/README.md#复测与代价)。
- [公开工程](../experiments/stage130/public/README.md)：每种写法 489 组、753 个观察时刻，另验 243 组双地址控制，其中 195 组含 X。寄存器组默认两版均为 12 FF、43 个通用组合单元、4 级；图像窗口为纯接线。iCE40 映射两者均无块 RAM，独立的显式同步 RAM 对照使用 1 个 `SB_RAM40_4K`。
- [保留迁移与独立修改](stage-130-hold.md)：电芯校准 1,215 组，含 1,055 组未知控制；调音台两份首稿各通过 8,192 组隐藏输入。给同型元素接错来源仍然能通过类型检查，必须按独立坐标预期复核。
