# 编译期计算、类型布局与命名

**设计决定。** 在 [F66 整数算术](constant-math.md) 上增加不可覆盖的派生量与模块内编译期函数。编译器在硬件 IR 之前求值。硬件信号不能传给编译期函数，普通 `fn` 即使传入常量也仍表示组合电路。编译、解释和导出使用同一次展开结果，不引入宿主语言或厂商运行时。

## 先减少需要维护的参数

[按字节分片](../experiments/constant_math/hold/answers/direct/1/fragment.xdl)的端口和模块体都需要总拍数。旧程序的普通端口读不到体内的 `TOTAL`，若把它改成普通参数，32 字节、32 位总线竟能被外部指定为 9 拍。[张量工程](../experiments/stage102/tensor/design/engine.xdl)的 X、Y 也可以从已有参数求出。两种情况都应当允许写一次公式，且不让调用者覆盖。

```xdl
module shape[BYTES: pos = 23, WORD_BITS: pos = 32,
             const STRIDE = WORD_BITS / 8,
             const TOTAL = $ceil_div(BYTES, STRIDE)](
    out count: uint[$uint_bits(TOTAL)]
) {
    drive count = TOTAL
}
```

先写可配置的正整数参数，再写 `const`。派生项按声明顺序读取前面的参数和派生项，允许为零。它们对端口、约束和模块体可见，不是公开实参、特化键或 `@verified` 的独立验证维度。模块体内的旧 `const` 不向普通端口泄漏。旧的可配置参数若改成派生量，必须同时迁移显式传值的调用方。

## 多次使用同一规则时再写函数

```xdl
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

`const fn` 在模块体开头的常量区声明。先索引函数，再求模块参数，允许调用稍后定义的函数。名称为普通标识符，同一模块内不与其他声明重名，不按实参重载。只有显式形参、不可变的局部 `let`、编译期运算和其他无环的 `const fn` 可以出现在函数体内。不捕获外部参数、类型、信号或文件。多处共用相同实参时优先派生量。函数只在需要实际结果时求值，但所有声明、调用、分支均须通过静态检查。

- `nat` 表示非负整数，`pos` 另要求大于零。正值条件在实际调用和返回边界检查。参数默认值保持原检查，即使外部覆盖也不能隐藏非法默认值。
- `bool` 表示编译期真假，不隐式变成引脚 `bit`。比较可产生布尔值，函数内可用 `!` 和 `?:`。条件两侧类型都要检查，求值只进入选中分支。可用返回 bool 的调用控制静态生成。既有硬件选择、`where` 单比较与 `@verified` 字面量规则不放宽。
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

类型查询复用打包布局，只接受 `bit`、`uint[宽度]` 和本模块已定义的记录、枚举类型，不接受信号、时钟、复位或方向接口。常量和布局形成依赖环时应报告整条路径，例如 `W → Packet → W`。位宽相同不意味着类型、字段顺序或时序相同。[BlockFold](../examples/native/BlockFold.xdl)交换两个字段后仍是 5 位，但原首拍输出 2 变成 4，必须另验字段身份和打包行为。

## 成本、诊断与兼容

求值域内只做确定的整数和类型运算。拒绝递归、外部输入和副作用。以执行步数、调用深度、整数位数和累计工作量约束求值，昂贵操作前检查。成功值按当前定义和规范化实参复用。不得缓存上次的错误位置、状态或部分结果。热编译的结果、限额与首次错误必须和干净构建相同。诊断包含运算位置、实参、调用链及实例。容量限制与参数合法性、验证覆盖分别处理。

## 实施和验收顺序

1. 固定命名，验证新旧位宽函数、普通标识符和精确除法。
2. 让签名派生量参与端口、`where`、子模块实参、生成与时序检查，拒绝外部覆盖。
3. 实现模块内 `const fn`，先校验定义、名字、参数和返回类型，再解释调用。
4. 在真实实例树检查缓存、预算、错误追溯和改错撤销。
5. 由布局计算打包宽度，核对同宽换序与循环依赖。
6. 复核布尔条件、未选分支和硬件边界。
7. 以普通 XDL 和隔离实验对照类型参数、受限类型构造。只有独立证明必要性才扩大核心。
8. 对照模块内函数、显式参数和普通模块复用。禁止共享声明、隐式查找和在核心运行包脚本。

所有正式语义遵循[四轮验收](circuit-validation.md#四轮验证与收录条件)。先登记工程和判据，候选冻结后开放独立迁移与修改，失败不以重跑抹去。器件频率及真人效率不由逻辑回放推断。

## 设计依据

- [lowRISC 参数约定](https://github.com/lowRISC/style-guides/blob/master/VerilogCodingStyle.md#parameterized-objects)区分可调参数和派生量。XDL 用显式 `const`，不依赖相邻参数的隐含修饰。
- [Rust 常量求值](https://doc.rust-lang.org/stable/reference/const_eval.html)允许同一函数在常量语境和运行期调用。XDL 只借鉴声明方式，不把错误的编译期调用降级为硬件。
- [Zig 编译期参数](https://ziglang.org/documentation/0.15.2/#Compile-Time-Parameters)与[执行预算](https://ziglang.org/documentation/0.15.2/#setEvalBranchQuota)展示了类型计算的能力和执行开销。先验证有限查询。
- [BSV 的 SizeOf](https://csg.csail.mit.edu/6.375/6_375_2019_www/resources/bsv-reference-guide.pdf#page=125)区分类型和数值，[Clash 的递归展开限制](https://docs.clash-lang.org/compiler-user-guide/developing-hardware/limitations.html)说明已知输入规模不等于可控的编译开销。
