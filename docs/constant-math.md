# F66　让参数公式留在编译期

**精确除法写 `/`，取整用 `$floor_div` 和 `$ceil_div`，计算数值位宽用 `$uint_bits`。** [F67](compile-time.md) 保留 F66 的 `$bits(n)` 数值含义，另用 `$packed_width(T)` 查类型布局。把波特率、时钟频率、字节数和总线宽度写成参数后，可以直接从参数算出计数终值、最后一个有效地址和端口位宽。运算规则见[语法](syntax.md#编译期运算)。

## 先确定哪一侧允许多一拍

[完整 Blink](../examples/blink/compare/Blink.xum) 的目标是频率准确。每个亮灭周期有两次翻转，因此 `CLK_HZ / (2 * BLINK_HZ)` 在 50 MHz、2 Hz 下得到 12,500,000。去掉括号变成 `(CLK_HZ / 2) * BLINK_HZ`，会每 50,000,000 拍才翻转一次，完整亮灭频率只有 0.5 Hz。这个错误的商也是整数，单靠整除检查无法发现。

若输入为 13 Hz、要求 2 Hz，每次翻转本应相隔 3.25 拍。精确除法在第 4 行第 25 列拒绝这个配置。取下界会得到 3 拍，LED 实际约 2.167 Hz；取上界会得到 4 拍，实际 1.625 Hz。只有需求允许这种偏差时才应改成取整。

[存储页](constant-math-domains.md)的取舍正好不同。13 字节按 4 字节组织，有 3 个完整的字，却需要 4 个存储位置。末字的写掩码仍要由工程决定。下面的组合例同时给出两种数量，并允许用户把自己的函数命名为 `ceil_div`。

```xumi
module Page[BYTES: pos = 13, WORD_BITS: pos = 32](
    in flag: bit, out inverted: bit,
    out full_words: uint[$uint_bits(BYTES)], out slots: uint[$uint_bits(BYTES)]
) {
    const STRIDE = WORD_BITS / 8
    fn ceil_div(v: bit) -> bit { return !v }
    drive full_words = $floor_div(BYTES, STRIDE)
    drive slots = $ceil_div(BYTES, STRIDE)
    drive inverted = ceil_div(flag)
}
```

`$ceil_div` 只依赖参数，最终成为常量 4。没有前缀的 `ceil_div(flag)` 是这里刻意同名的用户函数，随 flag 改变。两者在编辑器中也分开处理，改名不会碰到内建调用。真实例子见[同名函数、库和编辑恢复](constant-math-session.md)。

## 从旧写法迁移

| 旧代码 | 新代码 | 保留的含义 |
| --- | --- | --- |
| `exact_div(A, B * C)` | `A / (B * C)` | 必须整除，保留整个分母 |
| `exact_div(D, exact_div(A,B))` | `D / (A / B)` | 用括号保留内层除法的求值顺序 |
| `bits(D - 1)` 或 `$bits(D - 1)` | `$uint_bits(D - 1)` | 表示 0 到 D−1 所需位宽，D=1 仍为一位 |
| `import std.bits as bit_ops` | 保留别名或改为 `import std.bits` | 改简称时同时把调用改为 `bits.mask_merge` 等，库键不变 |

不要把旧内建调用批量替换成无括号的除法链。旧程序仍能使用原有调用；如果要新增 `fn bits` 或 `fn exact_div`，应先迁移原本指向内建的调用。同名声明在整个模块生效，包括模块头。详见[实测作用域](constant-math-session.md)。

私有版 1.0.1 和 103 本地候选早于这项改动。旧[五拍 Blink](../examples/blink/next.xum)和标准库文件沿用原有写法，原锁可以继续核对原始输入。新例子从当前源码构建。编辑器用户请同步更新[格式化与重命名工具](logical-editor.md)。

## 实现和验收

[F66 预登记](../experiments/constant_math/README.md)及[独立任务登记](../experiments/constant_math/hold/README.md)早于候选 `dcddd728`。Rust [解析器](../src/syntax/parser.rs)区分单斜线运算和双斜线注释，保留带前缀的调用位置；[常量求值](../src/elab/expr.rs)只接受展开期自然数，早于硬件运算和目标选择。Python 原型保留另一套整数判据。程序和库不需要 Python 才能使用这些语法。

| 验收 | 独立结果 |
| --- | --- |
| [最小正反例](../tests/constant_math.rs) | 512 组非负被除数与正除数。另查除零、负差、130 位边界、优先级、源区间、函数和记录、跳过未选中的静态分支。常量商只产生常量节点 |
| [串行通信与存储页](constant-math-domains.md) | 10 档各版 1,399 拍，10 项故障、6 项拒绝。四种输出去掉来源注释后相同。另用相同旧源码比较两版编译器，两个窗口均未超出 5% 风险线 |
| [保留工程](constant-math-hold.md) | 量化测量分选，5 档 3,728 拍，三种故障都在预期拍出现。取整方向错误会改变边界分类 |
| [独立配对修改](constant-math-hold.md#第四轮把固定分片改为参数化) | 两份首稿都通过 7 档 376 拍，含尾项、停顿及拒绝场景。只有一个样本对，不推断生产率 |

在无 Python、无源码仓库的隔离环境中，用编译后的 `xumi`、基础运行库和显式输入直接运行。新版 Blink 检查了复位及之后的 25,000,000 个沿，沿前、沿后均一致。与原程序用旧例并指定 2 Hz 的结果比较，四种输出关闭来源注释后逐字节一致。字级 RTLIL 只有比较、加法、选择、反相和寄存器。另用多文件工程对照隔离内外的四种导出。[常驻会话](constant-math-session.md)在两个引擎上各核对 11 个请求及故障恢复。

## 复测

从仓库根执行。默认 Rust 构建可以单独生成 RTL 和网表、进行解释仿真。完整回放需 Icarus、Yosys 和 Python 3.11+，选装 ORC 需要 LLVM 21。若同时构建不同特性，应分别指定 Cargo 输出目录，避免替换正在测试的可执行文件。

```sh
cargo build --locked --release --bin xumi
x=target/release/xumi
"$x" examples/blink/compare/Blink.xum -P CLK_HZ=12 --sim examples/blink/cycle.jsonl
"$x" examples/blink/compare/Blink.xum --emit rtlil
cargo test --locked --test constant_math --test constant_sessions
python3 -m experiments.constant_math.session.hardware --compiler "$x"
python3 -m experiments.constant_math.hold --compiler "$x"
```

旧编译器和新编译器的独立构建及对照方式见[第二轮复测](constant-math-domains.md#从仓库根复测)。同一程序与同一语法的重复回放不新增独立样本。
