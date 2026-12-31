# 第 145 阶段：用输入决定组合函数的位宽和符号

同一条乘法规则既要处理无符号字节数，又要处理补码测量值时，写一次规则，让调用方各自提供宽度。下面的两次 `product` 分别得到 `uint[7]` 和 `sint[7]`，不会生成重用同一乘法器的分时控制。

```xumi
module triple(in x:uint[3], in y:uint[4], in i:sint[3], in j:sint[4],
              out a:uint[7], out b:sint[7], out c:uint[4], out d:sint[4]) {
    fn product[A:type(int), B:type(int)](x:A, y:B) -> auto { return mul(x,y) }
    fn plus[T:type(int)](x:T, y:T) -> auto { return x +& y }
    drive a = product(x,y)
    drive b = product(i,j)
    drive c = plus(x,x)
    drive d = plus(i,i)
}
```

[运行三组输入](../experiments/stage145/README.md)。第一组两次乘法得到相同的输入位型：3 位的 111 和 4 位的 0111。无符号时结果是 49，补码时是 −7，输出位型是 121。签名中 `A` 与 `B` 可有不同宽度；同一个 `T` 的两份输入则必须是同一类型。

## 哪些地方需要写类型

- 模块的类型实参仍须显式指定。模块内的组合函数可从有类型的输入推导省略的类型实参，包括具名记录。同宽异名的记录不能混用。显式传入的项仍按名字匹配，未写出的项必须各自有唯一的输入依据。
- `plus(0, x)` 和 `plus(x, 0)` 都以 x 的类型检查 0。若 x 为 3 位无符号，可写 `plus[T = uint[3]](0, 0)`。只写 `plus(0, 0)` 时，即便输出端口宽度已知，仍报 `E_PARAM`。补上类型后，超出范围的数仍报 `E_RANGE`。
- `type(int)` 只接受 `uint` 和 `sint`，不接受 `bit`。函数形参也可限定 `type(uint)` 或 `type(sint)`。这些数值约束允许同类型输入做 `+%`、`-%`、`+&`、按位运算与比较。泛型函数体中需要同型的零时用 `T.zero`。原有 `type`、`type(word)` 不授予算术能力；模块的类型形参仍整体传递，不因约束开放字段、坐标或隐式转换。
- 数值泛型函数的 `-> auto` 从返回表达式求数值类型。保留进位的加法多 1 位，全积宽度为两个乘数宽度之和，两者保留输入符号。比较结果写 `-> bit`，回卷或同型选择建议写 `-> T`。返回位宽和接收端不匹配报 `E_TYPE`，不隐式截断。单独的 `auto` 不给字面量提供宽度；本地已声明同名类型时仍指该类型。
- `mul(a,b)` 要求同为补码或同为无符号，混符号时在调用处报 `E_TYPE`，附函数内运算位置。原有 `smul`、`umul` 语义不变。若模块已有名为 `mul`、`array_map`、`array_reduce` 的函数，调用仍指原声明。

## 展开定长数组

在[图像残差](../experiments/stage145/public/generic/energy.xum)中，先给每个元素各分配一份平方逻辑，再两两比较：

```xumi
fn square[T: type(int)](x: T) -> auto { return mul(x, x) }
fn larger[T: type(int)](a: T, b: T) -> T { return a > b ? a : b }
// 在同步块内，errors 和 Powers 的形状相同，后者每项宽度是前者的两倍。
let powers = array_map(Powers, errors, square)
let high_power = array_reduce(powers, larger)
```

- `array_map(目标数组类型, 源数组, 一元函数名)` 要求两侧形状一致。每项返回值必须匹配目标元素的实际类型、符号及布局。映射与归约的函数均须能从元素推导全部类型实参。
- `array_reduce(源数组, 二元函数名)` 从低坐标向高坐标相邻配对。奇数个元素时末项直接进入下一层；5 项时为 `f(f(f(a,b),f(c,d)),e)`。函数必须保持元素类型，单项数组也检查签名。用 `+&` 直接逐层加宽不满足这个条件；要全精度和可用 [`std.numeric.sum_tree`](stage-140-math.md)。不可交换或结合的运算要核实配对顺序。
- 这些结构在展开时生成固定连线和函数实例，数值在运行时计算。无状态、无额外周期，组合级数仍可能变化。函数必须是本模块内的闭合组合函数，不得捕获外部信号。数组与函数分别沿用 65,536 片段和 262,144 单位预算。

## 实现与验收

[函数绑定](../src/elab/functions.rs)先检查独立的函数体。带进位和全积的[类型计算](../src/elab/functions/numeric.rs)只记录形参及先前结果之间的依赖；实际类型确定后展开符号扩展与比较，沿用普通硬件 IR。[数组调用](../src/elab/functions/arrays.rs)在复制首个元素前核对签名。调用点及其内部表达式各有源码位置。编辑器支持追踪省略类型的调用以及单元素归约中不会生成硬件的回调。

1. [最小用例](../tests/numeric_functions.rs)与[既有显式调用](../tests/generic_functions.rs)：基线 `fb6f3edd` 记录三组位型，原程序在 `type(int)` 处拒绝。候选 `f83cd207` 检查符号、宽度、同宽记录、递归、归约顺序、显式消歧、129 位热改与撤销。开发时调试构建曾在 96 层推导调用耗尽栈；移出多余的内建运算分派栈帧后，同一用例通过。编辑器导航见 `1dea598b`。
2. [两类公开工程](stage-145-public.md)：图像残差和多路队列预留。每种写法各 1,542 拍，解释器和 ORC 分别核对；两种 RTL 和两级 RTLIL 综合前后共 96 条轨迹。同档同格式的硬件成本一致。这两组改一个乘数的宽度时，泛型版本各少改两处函数签名。
3. [独立保留工程与第四轮配对修改](stage-145-hold.md)单独核对首次迁移、故障、修改范围和实际归约结构。五项计量的一档中，Verilog 综合后组合单元从 1,759 增至 1,903，而门级直出综合后从 1,144 降至 1,137。即使功能相同，也须按选用的输出路径比较实际成本。

从仓库根运行 `cargo test --locked --features llvm-orc --test numeric_functions --test generic_functions --test pure_functions --test editor_navigation`；[工程隔离复测](../experiments/stage145/public/README.md#复测)从可执行程序、源文件和输入直接运行。
