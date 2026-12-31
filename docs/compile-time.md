# 编译期计算、类型布局与命名

**开发版已支持签名派生常量、模块内 `const fn`、编译期布尔条件和打包宽度查询。** 在 [F66 整数算术](constant-math.md) 基础上，区分类型布局和数值位数。编译器在硬件 IR 之前求值。硬件信号不能传给编译期函数，普通 `fn` 即使传入常量也仍表示组合电路。编译、解释和导出使用同一次展开结果，不引入宿主语言或厂商运行时。

一列宽度用[编译期列表](stage-121.md)，编号、宽度和前驱必须一起修改时用[记录表](stage-131-lists.md)。`$index` 按值找到唯一位置，`$gather` 按位置重排行，`$map` 对一列逐项调用编译期函数。通用模块用[显式类型参数](stage-131-types.md)保留调用方的不同载荷。这些信息都在展开时确定，不能隐式导入其他模块的声明。

## 让记录自动对齐到整字节

[字节对齐例](../examples/compile_time/frame.xum)将一位有效标志和 W 位载荷打包。默认 12 位载荷加一位标志，补 3 个高位零后得到 16 位。W 改成 15 后刚好对齐，静态分支去掉填充，不会构造零位向量。两种配置用同一份源码。普通编译和解释只需开发版的 `xumi` 和输入文件。

```sh
cargo build --release --locked --bin xumi
x=target/release/xumi
"$x" examples/compile_time/frame.xum --sim examples/compile_time/frame.jsonl
"$x" examples/compile_time/frame.xum -P W=15 --emit sv
```

按[编辑器说明](logical-editor.md#定位编译期表达式)可在函数调用、形参、派生量和类型之间跳转。若工具仍把 `$uint_bits` 拆开，请与编译器一起更新。私有版 1.0.1 和 103 本地候选早于这些改动。

## 先减少需要维护的参数

[按字节分片](../experiments/constant_math/hold/answers/direct/1/fragment.xdl)的端口和模块体都需要总拍数。旧程序的普通端口读不到体内的 `TOTAL`，若把它改成普通参数，32 字节、32 位总线会允许调用方把总量指定为 9 拍。[张量工程](../experiments/stage102/tensor/design/engine.xum)的 X、Y 也可以从已有参数求出。这两种情况都适合只写一次公式，禁止外部覆盖。

```xumi
module shape[BYTES: pos = 23, WORD_BITS: pos = 32,
             const STRIDE = WORD_BITS / 8,
             const TOTAL = $ceil_div(BYTES, STRIDE)](
    out count: uint[$uint_bits(TOTAL)]
) {
    drive count = TOTAL
}
```

先写[可配置的值参数](stage-158-params.md)和类型形参，再写 `const`。额外级数可用 `N: nat = 0`，开关用 `ON: bool = false`；只有必须大于零的值才用 `pos`。派生项按声明顺序读取前面的参数和派生项，允许为零。它们对端口、约束和模块体可见，不是公开实参、特化键或 `@verified` 的独立验证维度。模块体内的旧 `const` 不向普通端口泄漏。旧的可配置参数若改成派生量，必须同时迁移显式传值的调用方。

## 多次使用同一规则时再写函数

```xumi
module sizes[N: pos = 13, const WORD = align_up(N, 4)](
    out bytes: uint[$uint_bits(WORD)]
) {
    const fn align_up(n: nat, stride: pos) -> nat {
        let groups = $ceil_div(n, stride)
        return groups * stride
    }
    drive bytes = WORD
}
```

`const fn` 在模块体开头的常量区声明。先索引函数，再求模块参数，允许调用稍后定义的函数。名称为普通标识符，同一模块内不与其他声明重名，不按实参重载。只有显式形参、不可变的局部 `let`、编译期运算和其他无环的 `const fn` 可以出现在函数体内。不捕获外部参数、类型、信号或文件。多处共用相同实参时优先派生量。编译器检查每个函数定义，包括未被调用的函数及函数体中未选中的条件臂。只在实际调用时求值。例如在函数体中写 `return n == 0 ? 0 : 12 / n`，当 n 为零时不会执行除法。

- `nat` 表示非负整数，`pos` 另要求大于零。正值条件在实际调用和返回边界检查。参数默认值保持原检查，即使外部覆盖也不能隐藏非法默认值。
- `bool` 表示编译期真假，不隐式变成引脚 `bit`。比较可产生布尔值，函数内可用 `!` 和 `?:`。条件两侧类型都要检查，求值只进入选中分支。可用返回 bool 的调用控制静态生成。硬件选择仍需一位条件。模块约束保持单比较，例如 `where ON == true`；覆盖可写 `@verified(N == 0, ON == false)`。
- `const fn = 1` 仍是名为 fn 的常量。只有 `const fn 名称(` 开始函数声明。`nat`、`bool`、`type`、`ct` 不增加全局保留字。

## 把数值宽度和类型宽度分开

| 写法 | 回答的问题 | 结果 |
| --- | --- | --- |
| `$uint_bits(8)` | 无符号数 8 最少需要几位 | 4 |
| `$uint_bits(8 - 1)` | 8 个位置的最大下标需要几位 | 3 |
| `$uint_bits(0)` | 一路选择的下标要留几位 | 1 |
| `$packed_width(uint[8])` | 已知类型的打包宽度 | 8 |
| `$packed_width(Result)` | 按本模块记录或枚举的实际编码求宽 | 由布局决定 |

`$` 只用于编译器内建调用。保留 `$bits(n)`、`bits(n)` 的旧数值含义，不按实参把它们改成类型反射。`exact_div(a,b)` 兼容，推荐 `a / b`。旧裸名只在不存在同名函数或数据类型时解释为内建。用户自定义的编译期函数与普通函数都不加前缀。

类型查询复用打包布局，接受 `bit`、`uint[宽度]`、`sint[宽度]`、本模块定义的记录、枚举、数组及已绑定的类型形参，不接受信号、时钟、复位或方向接口。先求公开参数默认值，再按常量与布局的依赖顺序计算。公开参数默认值不能依赖模块内的具名类型，派生量可以。常量和布局形成依赖环时报告整条路径，例如 `W → Packet → W`。位宽相同不意味着类型、字段顺序或时序相同。[BlockFold](../examples/native/BlockFold.xum)交换两个字段后仍是 5 位，但原首拍输出 2 变成 4，必须另验字段身份和打包行为。

## 成本、诊断与兼容

[检查器](../src/elab/constant/check.rs)把闭合的函数体转成带源码位置的指令，先检查调用图、实参类型和两臂结果，再由[求值器](../src/elab/constant.rs)在展开时执行。函数不能访问文件、网络、系统时间或随机数。使用大整数计算，不会按主机字宽截断。以下是工具资源上限，和 `where` 的结构限制、`@verified` 的验证范围分开。

| 对象 | 限额与处理 |
| --- | --- |
| 单个整数 | 最多 1,048,576 位。超长十进制字面量先按有效数字筛查。乘法可确定越界时在相乘前拒绝 |
| 函数调用图 | 禁止自递归、互递归，最长链 64 次。条件分支不能隐藏递归 |
| 列表或记录表 | 单个集合最多 65,536 个整数单元。重排、索引和函数映射也计入求值预算 |
| 单个特化 | 最多 4,194,304 个求值步骤、1,073,741,824 个工作单位。按中间结果位数计量，乘除另计两个操作数的 64 位字数之积。详见[预算实现](../src/elab/constant/limits.rs) |
| 工程 | 不同特化累计上限为单特化的 16 倍。缓存命中仍计同一份逻辑工作。复用子树会超限时按原顺序重新定位，报 `E_LIMIT` |
| 函数结果缓存 | 每次构建、每个模块最多 4,096 条，键和值估算总量不超过 1 MiB。达到缓存上限只停止新增，不改变可执行性 |

同一份不可变源码和作用域可跨请求复用**函数指令**。参数值缓存只在同一构建内按模块、函数和规范化实参复用，不保存上次的错误或仿真状态。编译期函数不捕获外部值，因此不需要靠字符串拼接或猜测隐含依赖来判断缓存有效性。

## 逐项验收与采用决定

设计合同最初提交于 `becc23d2`。[独立任务](../experiments/compile_time/hold/README.md)在 `13a91bdf` 登记，语义与实现冻结于 `26f2e6d7`，`0cea15d7` 才公开原始输入。第一次通过与后续性能复验分开计数。

| 项目 | 结果 |
| --- | --- |
| 命名与派生量 | [最小正反例](../tests/derived_parameters.rs)核对覆写、作用域、零值和验证声明。[张量阵列](compile-time-integration.md)的公开参数从 9 个减到 7 个，旧调用若传 X 或 Y 会定位到声明处并拒绝。只迁移顶层时复用 7/8 份特化 |
| 用户函数与条件 | [边界测试](../tests/const_functions.rs)检查未调用函数、显式传参、分支类型、选中臂错误位置和调用图。预检曾将 `pos` 返回零定位在未执行分支，现指向实际返回值。硬件数据误入展开期会被拒绝 |
| 缓存和限额 | [64 路工程](compile-time-perf.md)热编辑、撤销及旧锁核验通过。第 22 个不同特化越界时，预检误报顶层参数。现在两组冷热诊断都指向实际叶实例，N 分别为 22 和 26。另查[多包接口和原尺寸卷积](compile-time-domains-tile.md) |
| 布局和生成 | [打包宽度](../tests/packed_width.rs)覆盖 1、7、65、129 位与嵌套记录。[分片控制](compile-time-domains.md)十档每版 536 拍；[归约器与采样槽](compile-time-domains-fold.md)每版 9,388 组输入。四种输出对照，保留同宽错序的行为反例 |
| 保留任务与修改 | [点阵工程与脉冲编辑](compile-time-hold.md)分别验证 334、300 拍；两份独立修改均首稿通过。硬件成本一致，不据一对作答推断开发效率 |
| 类型参数和类型函数 | [隔离试验](compile-time-types.md)跑通排序和轮询。普通 `uint[$packed_width(T) + K]`（T 为已声明的本地类型）能生成同成本电路。外部模板在两窗枚举改名时分别多等约 66、72 µs。当时保留试验。第 115 阶段已支持显式 `T: type`，返回类型的函数仍是试验 |
| 公共规则复用 | [四种写法](compile-time-reuse.md)各对照实际接收与输出。两端必须同步变化时，让上层调用编译期函数并传入数值。独立变化时保留局部函数。只有共同演进的电路才提取为模块，不跨库导入声明 |

首轮采样中，点阵的非法参数诊断有两个窗口比原内联写法慢约 10 µs。拆分显示加入声明而不调用就增加了成本。`02b79c42` 复用未修改源码的检查结果，同一份新源码的首次错误等待 P95 分别缩短 5.089、4.669 µs。优化版上的新旧写法仍差 5.330、5.861 µs，见[原始与复测数据](compile-time-hold.md#同一份源码不再重复检查函数体)。因此不为单次简单算术强制引入函数。

## 合并后的复验

使用 `02b79c42` 的编译器重新执行 64 路工程、张量阵列、点阵与脉冲任务、N5 原尺寸卷积及跨包改名。四份结果均与冻结时的归档逐字节一致。两档小阵列实际重跑了四种输出综合前后回放；N5 原尺寸按演算结果与四份导出验收，没有把局部硬件回放计为整机综合。仅使用系统基础运行库、`xumi` 和显式输入的隔离环境中，字节对齐例通过 4 组输入；另一个带标准库和子模块的工程也完成了四格式导出及解释仿真。

Rust 默认与 LLVM ORC 构建分别通过 554、575 项测试，默认 release 另过 11 项单列检查。关闭默认特性的语法与编译期定向检查通过 84 项。Python 合并回归共 852 个测试模块、3,533 项。各构建的重叠用例不相加。

## 从仓库根复核

```sh
cargo test --locked --test derived_parameters --test const_functions --test packed_width
cargo test --locked --test constant_math --test constant_sessions
python3 -m unittest experiments.editor.test_constant_names experiments.editor.test_constant_scope
```

各工程报告给出固定源码、独立判据、失败及复测命令。比较原版与新程序时，按[构建说明](compile-time-perf.md#复测)分别从 Git 取修订。没有用数字仿真或综合单元数推断器件时序。

## 设计依据

- [lowRISC 参数约定](https://github.com/lowRISC/style-guides/blob/master/VerilogCodingStyle.md#parameterized-objects)区分可调参数和派生量。Xumi 用显式 `const`，不依赖相邻参数的隐含修饰。
- [Rust 常量求值](https://doc.rust-lang.org/stable/reference/const_eval.html)允许同一函数在常量语境和运行期调用。Xumi 只借鉴声明方式，不把错误的编译期调用降级为硬件。
- [Zig 编译期参数](https://ziglang.org/documentation/0.15.2/#Compile-Time-Parameters)与[执行预算](https://ziglang.org/documentation/0.15.2/#setEvalBranchQuota)展示了类型计算的能力和执行开销。先验证有限查询。
- [BSV 的 SizeOf](https://csg.csail.mit.edu/6.375/6_375_2019_www/resources/bsv-reference-guide.pdf#page=125)区分类型和数值，[Clash 的递归展开限制](https://docs.clash-lang.org/compiler-user-guide/developing-hardware/limitations.html)说明已知输入规模不等于可控的编译开销。
