# XDL 初始语法草案

**初选 `next`。** 一个寄存器只有一条下一拍方程，一个输出只有一个具名驱动。下文记录首轮单模块对照，新增的 `where`、`inst` 与 `实例名.端口名` 见[第二阶段模块规则](modules.md)。存储端口、`channel`、`send` 和 `accept` 见[第三阶段规则](storage.md)。另两套候选语法留作对照，工作量、验证条件和保留意见见[选型记录](syntax-results.md)。

Rust 版已用[时钟属性、`timing` 声明和独立 `.xdlt` 约束](timing.md#三种入口怎样选择)实现[单模块主钟检查](stage-6c.md)。`in clk: clock @period(20ns)` 约束周期，数据端口的 `@src` 仍指时钟域。`//` 始终是注释，`where` 只检查展开参数。下文的现有原型示例不依赖新增语法。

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

## 范围

首轮对照之后已加入同域 RAM 和有握手的跨域队列。通用动态索引、有符号数、自动调度和完整四态语义仍待定义。现有[输出器](compiler-evaluation.md#第四阶段输出规划)支持两种 RTL、字级 RTLIL 和通用门网表，另有[二态本机仿真](native.md)。原型的 Python 实现不限制正式编译器的实现语言。
