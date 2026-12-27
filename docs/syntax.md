# XDL 初始语法草案

**初选 `next`。** 一个寄存器只有一条下一拍方程，一个输出只有一个具名驱动。下文记录首轮单模块对照，新增的 `where`、`inst` 与 `实例名.端口名` 见[第二阶段模块规则](modules.md)。存储端口、`channel`、`send` 和 `accept` 见[第三阶段规则](storage.md)。另两套候选语法留作对照，工作量、验证条件和保留意见见[选型记录](syntax-results.md)。

**[源码库](source-libraries.md)** 在 Rust 默认构建中可用。独立的 `library` 声明列出 `export` 和 `private` 模块。模块文件在 `module` 前可写[逻辑导入](logical-libraries.md) `import common.blocks as Blocks`，或按相对路径写 `import Blocks from "blocks.xdl"`。实例写作 `inst u = Blocks.Buffer(d = d)`。这些位置的关键字不占用原来合法的普通信号名。

**[局部类型](stage-43.md)已在 Rust 默认构建启用。** 局部绑定可写作 `let name = expr`，或在名字后指定结果类型，例如 `let stride: uint[W] = 5` 和 `let ready: bit = busy ? 0 : 1`。标注可传给嵌套选择的分支，`let x: uint[8] = 1 +% 2` 仍因两个操作数均未定宽而被拒绝。检查常量范围与表达式宽度，参数改窄可能报错。没有新增定宽后缀或从下游使用点反推宽度。见[完整规则和正反例](stage-12c.md)。

Rust 版已用[时钟属性、`timing` 声明和独立 `.xdlt` 约束](timing.md#三种入口怎样选择)实现[单模块主钟检查](stage-6c.md)。`in clk: clock @period(20ns)` 约束周期，数据端口的 `@src` 仍指时钟域。`//` 始终是注释，`where` 只检查展开参数。下文的现有原型示例不依赖新增语法。

## Rust 定宽位操作

`shl(x,k)` 左移，`shr(x,k)` 逻辑右移，`sar(x,k)` 按原符号位填充右移。x 为定宽 uint，结果同宽。k 是硬件 uint 或编译期自然数。完整距离达到字宽后全部填充。需要截取低位时调用方显式切片。`repeat(x,N)` 将硬件 bit 或 uint 拼接 N 份，N 必须是编译期正整数，结果为 uint。四个名字仍可作普通标识符。见[四轮验证及硬件取舍](stage-48.md)。

```xdl
module Align[W: pos = 8](in data: uint[W], in distance: uint[bits(W)],
    in enable: bit, out aligned: uint[W]) {
    let mask = repeat(enable, W)
    drive aligned = sar(data, distance) & mask
}
```

## Rust 定宽全积

`umul(a,b)` 将两个输入解释为无符号数，`smul(a,b)` 将两个输入分别按自己的最高位解释为补码。a 与 b 必须是已有宽度的硬件 `uint[A]`、`uint[B]`，A、B 可以不同。两者均返回 `uint[A+B]`，没有隐式状态。补码解释仅用于这次运算，比较和后续表达式仍按结果类型处理。例如，3 位的 7 与 5 位的 2 用 `smul` 得到 8 位的 254，即 −2 的位型。混合符号时先给无符号一侧显式补一个高位零，再用 `smul`。

```xdl
module Gain(in sample: uint[12], out product: uint[20]) {
    let gain: uint[8] = 155
    drive product = smul(sample, gain)
}
```

此例系数为 −101。裸常量没有操作数宽度，`smul(sample,155)` 会报错。`*` 仍用于静态求值。两个内置名仍可用作普通标识符。见[四轮证据和目标选择](stage-50.md)以及[结合移位与标准库的完整示例](../examples/word_view/ProductView.xdl)。

Rust 默认特性为 `local-types`、`word-ops` 和 `full-product`。用 `--no-default-features` 对照旧入口，分别加 `--features` 启用子集。旧开关 `experimental-local-types`、`experimental-word-ops` 和 `experimental-product` 仍可用。

## 从分频 Blink 看差别

以下是[可直接编译的 next 实现](../examples/blink/next.xdl)。模块声明中的两个正整数在展开时求值，端口传输的是电路信号。

```text
module Blink[CLK_HZ: pos = 50_000_000, BLINK_HZ: pos = 1](
    in clk: clock, in rst: bit, out led: bit
) {
    const HALF = exact_div(CLK_HZ, 2 * BLINK_HZ)

    sync rising(clk) reset high(rst) {
        reg count: uint[bits(HALF - 1)] = 0
        reg lit: bit = 0
        let tick = count == HALF - 1

        next count = tick ? 0 : count +% 1
        next lit = tick ? !lit : lit
        drive led = lit
    }
}
```

输入时钟是唯一时钟。同步高有效复位把两个寄存器清零。解除复位后，每经过 HALF 个上升沿翻转一次 LED，完整亮灭周期要两次翻转。默认 HALF 为 25,000,000，计数器宽 25 位。若 HALF 为 1，每拍翻转，计数器仍有一位。无法整除、频率为零或负数会在生成 RTL 前报错。

例如用 12 Hz 输入得到 2 Hz 输出，HALF 为 3。下表在每次上升沿更新完成后采样。

| 解除复位后经过的上升沿数 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| count | 0 | 1 | 2 | 0 | 1 | 2 | 0 | 1 |
| led | 0 | 0 | 0 | 1 | 1 | 1 | 0 | 0 |

[clocked](../examples/blink/clocked.xdl)沿用相同的寄存器声明与 `tick`，把更新写成控制流。一个分支中没有对 `lit` 赋值，就保持旧值。

```text
if tick {
    count <- 0
    lit <- !lit
} else {
    count <- count +% 1
}
comb { led = lit }
```

[step](../examples/blink/step.xdl)按状态声明顺序同时给出所有新值，输出也按端口声明顺序绑定。

```text
state (count: uint[bits(HALF - 1)], lit: bit) = (0, 0)
let tick = count == HALF - 1
step = tick ? (0, !lit) : (count +% 1, lit)
emit (lit)
```

三者都读取边沿前的寄存器，统一提交新值。输出是组合连接，放在时钟域内也不额外增加一拍。复位优先于普通更新，声明中的常量是同步复位值。上电到首次有效复位前的寄存器值没有保证。

## 首轮三种方案的公共语法

以下是三种方案评测时使用的单域子集。新增的正负沿、同一状态双沿仿真、高低电平锁存、具名域、复位与电平同步器见[时钟设计与可运行样例](clocking.md)。

以下 EBNF 用引号表示字面符号，用方括号表示可选，用花括号表示重复。`id` 为非保留的 ASCII 标识符，十进制数字可用下划线分组。`//` 注释到行末。换行和缩进不影响语义，语句不需要分隔符。

```ebnf
module  = "module" id [ "[" param { "," param } "]" ]
          "(" port { "," port } ")" "{"
          { "const" id "=" constant } ( comb_body | domain ) "}" ;
param   = id ":" "pos" "=" constant ;
port    = "in" id ":" ( "clock" | type ) | "out" id ":" type ;
type    = "bit" | "uint" "[" constant "]" ;
domain  = "sync" "rising" "(" id ")" "reset" "high" "(" id ")" "{" seq_body "}" ;
binding = "let" id "=" expr ;
reg     = "reg" id ":" type "=" constant ;
```

- 参数支持通过 `-P 名称=正整数` 覆盖。先声明再引用。常量使用非负整数和 `+`、`-`、`*`、`exact_div(a,b)`、`bits(x)`。减法不能得到负数。精确除法拒绝零除数和余数。`bits(x)` 是表示 x 所需的最小无符号位宽，最少一位。
- `let` 绑定组合表达式，不引入状态。表达式能读输入、常量、旧寄存器值和前面的绑定。不能把时钟当成数据，不能读输出或正在更新的下一拍值。此处的单域简写只允许一个时钟输入。
- `bit` 表示逻辑位，`uint[W]` 表示无符号向量，W 必须为正。即使 W 为 1，二者也有不同类型。字面量由目标或另一操作数确定类型，超界报错。没有隐式窄化。没有足够类型信息的表达式需改为常量或提供有类型的操作数。
- 组合条件需要 `bit`，两分支类型一致。优先级由高到低为 `!`、`*`、加减类、比较类、`&`、`^`、`|`、`?:`。三元条件右结合。位运算和比较的两侧类型一致。

| 操作 | 结果 |
| --- | --- |
| `a +% b`、`a -% b` | W 位无符号回绕，加减均按模 2 的 W 次幂计算 |
| `a +& b` | 两个 W 位无符号数得到 W+1 位结果 |
| `!`、`&`、`^`、`\|` | 逻辑非只接受 bit，按位二元运算保持输入类型 |
| `==`、`!=`、`<`、`<=`、`>`、`>=` | 比较得到 bit |
| `cat(a,b)` | a 为高位，b 为低位，返回宽度之和的 uint |
| `slice(x,hi,lo)`、`bit_at(x,i)` | 闭区间切片得到 uint，单独取位得到 bit。索引必须是界内常量 |

Rust 的 `next` 存储声明和端口次序见[原生存储](storage.md#rust-存储与镜像)。镜像通过 `init` 引用构建输入，下方保留首轮对照的三种主体文法。

## 三种主体文法

每个模块只用一种方案。纯组合模块省略状态声明、状态更新和时钟域，保留绑定与输出部分。下面的 `seq_body` 和 `comb_body` 对每个方案分别定义。

### next · 具名下一状态

```ebnf
seq_body  = { reg } { binding } { "next" id "=" expr } outputs ;
comb_body = { binding } outputs ;
outputs   = "drive" id "=" expr { "drive" id "=" expr } ;
```

每个寄存器恰有一条 `next`，每个输出恰有一条 `drive`。保持原值要写出旧值。例如 `next count = enable ? count +% 1 : count`。重复赋值报 `E_DUP`，没有定义报 `E_MISSING`。

### clocked · 条件更新

```ebnf
seq_body  = { reg } { binding } { write } outputs ;
comb_body = { binding } outputs ;
write     = id "<-" expr | "if" expr "{" { write } "}" [ "else" "{" { write } "}" ] ;
outputs   = "comb" "{" { assign } "}" ;
assign    = id "=" expr | "if" expr "{" { assign } "}" [ "else" "{" { assign } "}" ] ;
```

`<-` 写寄存器，`=` 写组合输出。寄存器至少有一个写入点。分支未写时保持，组合输出则必须在每条路径赋值。相互独立的两个 `if` 即使条件互斥也不能分别写同一目标，原型只承认显式的互斥分支。需要优先级时用嵌套分支。

### step · 整体状态转移

```ebnf
seq_body  = "state" "(" field { "," field } ")" "=" initial
            { binding } "step" "=" ( tuple | condition "?" tuple ":" tuple ) outputs ;
comb_body = { binding } outputs ;
field     = id ":" type ;
initial   = "(" constant { "," constant } ")" ;
tuple     = "(" expr { "," expr } ")" ;
outputs   = "emit" tuple ;
```

状态转移两边都要返回完整元组，单元素也要有括号。整体条件只有一层，字段内可继续使用三元表达式。长度与类型都检查，但同型字段交换不触发类型错误。

## Rust 跨实例接线

模块先收集所有实例的特化签名，再按各端口所属域检查具名输入和表达式。`u.y` 可读取稍后声明的实例输出，也能在 `u` 自己的输入表达式里使用。`let` 仍从声明后可见。读取子实例输入、未知输出或尚未声明的 `let` 报 `E_NAME`。端口方向和位宽按 [7a 的规则](stage-7a.md)检查。时钟与复位按[单钟层次复位](clocking.md#单钟层次复位)和[多域映射](clocking.md#多时钟层次与同步释放)检查。跨域数据连接仍报 `E_CDC`。

[两个队列串联](../experiments/hierarchy_probe/Pipe.xdl)时，`a` 读 `b.ready_in`，`b` 读 `a.valid_out` 和 `a.data_out`。交换下面两句不改变传输或延迟。

```xdl
inst a = Fifo2(clk = clk, rst = rst, valid_in = valid_in, data_in = data_in, ready_out = b.ready_in)
inst b = Fifo2(clk = clk, rst = rst, valid_in = a.valid_out, data_in = a.data_out, ready_out = ready_out)
```

如果 `Pass` 直接以 `d` 驱动 `q`，则 `inst a = Pass(d = b.q)` 和 `inst b = Pass(d = a.q)` 构成组合环。编译时报 `E_COMB_LOOP`，按读取方向列出 `a.q → a.d → b.q → b.d → a.q` 及源码位置。若 `q` 由寄存器驱动，读取的是旧状态，当前组合路径到此结束。递归实例化仍报 `E_CYCLE`。

[当前检查](../src/project/connections.rs)按信号和端口跟踪依赖，包括选择器两臂。它可能拒绝只有拆到单比特或证明条件互斥才知道无环的写法。可先将互不依赖的字段拆成具名端口。极长环路的诊断在约 64 KiB 处标明截断，仍返回失败。握手协议本身对组合依赖的额外限制需要独立验收。

## 范围

首轮对照之后已加入同域 RAM 和有握手的跨域队列。通用动态索引、有符号数、自动调度和完整四态语义仍待定义。现有[输出器](compiler-evaluation.md#第四阶段输出规划)支持两种 RTL、字级 RTLIL 和通用门网表，另有[二态本机仿真](native.md)。原型的 Python 实现不限制正式编译器的实现语言。
