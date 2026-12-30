# XDL 语法与硬件行为

**开发版采用 `next`。** 一个寄存器只有一条下一拍方程，一个输出只有一个具名驱动。下文记录首轮单模块对照，新增的 `where`、`inst` 与 `实例名.端口名` 见[第二阶段模块规则](modules.md)。类型化 RAM、独立读写时钟与跨域通道见[存储端口与冲突](storage.md#ram-端口与冲突)。设计内检查用 [`verify`](#沿前和沿后验证)。另两套候选语法留作对照，工作量、验证条件和保留意见见[选型记录](syntax-results.md)。

**[源码库](source-libraries.md)** 在 Rust 默认构建中可用。独立的 `library` 声明列出 `export` 和 `private` 模块。模块文件在 `module` 前可写[逻辑导入](logical-libraries.md) `import common.blocks as Blocks`，或按相对路径写 `import Blocks from "blocks.xdl"`。实例写作 `inst u = Blocks.Buffer(d = d)`。这些位置的关键字不占用原来合法的普通信号名。

**模块内的声明。** 记录、枚举、数组、方向接口、常量和函数的作用域限于定义它们的模块。库只导出模块，`import` 不会把其他文件的声明带入当前作用域。多个模块确实需要复用同一段逻辑时，可把它封装成带具名端口的[私有模块](source-libraries.md#从零创建库)。

**[局部类型](stage-43.md)已在 Rust 默认构建启用。** 局部绑定可写作 `let name = expr`，或在名字后指定结果类型，例如 `let stride: uint[W] = 5` 和 `let ready: bit = busy ? 0 : 1`。标注可传给嵌套选择的分支，`let x: uint[8] = 1 +% 2` 仍因两个操作数均未定宽而被拒绝。检查常量范围与表达式宽度，参数改窄可能报错。没有新增定宽后缀或从下游使用点反推宽度。见[完整规则和正反例](stage-12c.md)。

Rust 版已用[时钟属性、`timing` 声明和独立 `.xdlt` 约束](timing.md#三种入口怎样选择)实现[单模块主钟检查](stage-6c.md)。`in clk: clock @period(20ns)` 约束周期，数据端口的 `@src` 仍指时钟域。`//` 始终是注释，`where` 只检查展开参数。下文的编译期除法与带前缀函数使用开发版语法。

## 在当前程序上查语法

运行 [`xdl explain`](stage-157.md) 列出本构建支持的主题。比如 `xdl explain sync` 给出一个可直接保存的电路，并在注释中附上复位、采样、保持三拍的输入和预期。

**独立语句可交错，时钟语义不变。** 在组合模块和同步块中，局部 `let`、`inst` 和静态 `if`、`for` 可以与 `drive` 交错；同步块还可交错写 `next`。寄存器仍要在块首声明。下例第二条更新读的是旧的 a，并不读取前一行计划写入的 b：

```xdl
reg a: bit = 0
reg b: bit = 1
next a = b
drive x = a
let prior = a
drive y = b
next b = prior
```

运行[完整电路](stage-158-order.md)，复位后两位从 01 变成 10，再回到 01。局部值仍从声明后可见；子实例输出按[原有跨实例规则](#rust-跨实例接线)解析。静态块可以产生绑定，不能在块内重复声明寄存器或写 `next`、`drive`。存储端口、通道端点及直接 `connect` 仍按原段落书写。

## 编译期运算

**分频必须精确，分组需要决定如何处理尾项。** 在参数和常量表达式里直接用 `/` 表示整除。必须保留不足一组的尾项时选 `$ceil_div`，只数完整组时选 `$floor_div`。下表的计算都在展开时完成，不会在 RTL 或网表里生成除法器。

| 需求 | 写法 | 结果 |
| --- | --- | --- |
| 50 MHz 输入，每秒亮灭两次 | `50_000_000 / (2 * 2)` | 每 12,500,000 拍翻转一次 |
| 整除失败 | `13 / 4` | 在 `/` 处报 `E_DIV`，不截断 |
| 13 字节里有几个完整的 4 字节字 | `$floor_div(13, 4)` | 3 |
| 容纳 13 字节需要几个 4 字节字 | `$ceil_div(13, 4)` | 4，最后一个字只有 1 字节有效 |
| 表示最大值 n 的无符号宽度 | `$uint_bits(12_499_999)`、`$uint_bits(0)` | 24 位、1 位 |

- **运算域。** 展开期自然数用大整数精确计算，受[编译器资源限额](compile-time.md#成本诊断与兼容)约束。`+`、`-`、`*`、`/` 只接受编译期操作数；减法结果不能为负，三种除法都拒绝零除数。`*` 与 `/` 优先级相同，从左到右计算。写 `CLK_HZ / (2 * BLINK_HZ)` 时不能省略括号。省略后会先除以 2 再乘闪烁频率。`//` 仍是行注释。
- **使用位置。** 参数默认值、子模块参数、`const`、`where` 比较两侧、位宽、存储深度、静态生成边界、静态索引及硬件表达式中的常量部分共用这些规则。结果可以为 0，但 `pos` 和位宽仍要求正值。未选中的静态分支不求值。`@verified` 只比较参数和字面量。约束中的求值失败仍由 `E_CONSTRAINT` 报告，子模块参数仍由 `E_CONST` 报告。
- **硬件边界。** `data / 2` 中的 data 如果是输入端口或寄存器，编译器会拒绝。需要定宽逻辑时显式使用 `+%`、`+&`、`-%`、`umul`、`smul` 等运算。即使实参都是字面量，模块内的 `fn` 也仍是组合硬件函数，不能拿来计算位宽。
- **名称。** `$` 必须和函数名连写。`$uint_bits`、`$packed_width`、`$floor_div`、`$ceil_div` 是编译期内建函数，无需导入。未加前缀的 `bits`、`exact_div`、`floor_div`、`ceil_div` 均可作用户标识符。`floor_div` 和 `ceil_div` 没有无前缀的内建写法。

旧程序的 `$bits(n)` 始终保留原来的数值含义。`bits(n)` 和 `exact_div(a,b)` 继续可用。模块内若有同名函数或具名数据类型，裸调用由该声明解析，包括出现在声明之前的调用。添加这种声明之前，先把旧内建调用改为 `$uint_bits(n)` 和 `(a) / (b)`，在乘除链里替换整个调用时保留外层括号。普通信号和库简称不占用函数名。见[同名切换与回退](constant-math-session.md)和[完整验收](constant-math.md)。

## 编译期函数与类型宽度

[完整设计和验收](compile-time.md) · [可运行的字节对齐例](../examples/compile_time/frame.xdl)

```xdl
module shape[BYTES: pos = 23, WORD_BITS: pos = 32,
             const STRIDE = WORD_BITS / 8,
             const TOTAL = $ceil_div(BYTES, STRIDE)](
    out count: uint[$uint_bits(TOTAL)]
) {
    drive count = TOTAL
}
```

- **声明位置。** 参数列表先写公开的值参数和显式类型形参，再逐个写 `const 名称 = 表达式`。派生量可为零，不能在调用、`-P` 或 V1 中覆盖。不能用派生量代替 `@verified` 中的公开参数。普通端口和 `where` 看不到模块体里的局部常量。
- **函数。** 模块体开头的常量区可交错声明 `const` 和 `const fn`，随后才是记录、枚举、数组、方向接口及硬件函数。编译期函数可被头部和较早函数调用。按位置传至少一个显式实参，局部 `let` 先定义后使用，最后一条为 `return`。不能捕获模块变量或递归调用。
- **类型。** 形参和返回类型可写 `nat`、`pos` 或 `bool`。在 `const fn` 中比较自然数得到 `bool`，可取反、传给其他函数，或作为 `?:` 条件。静态 `if` 可直接使用布尔函数调用。函数体两臂都检查类型，只求选中臂的值。布尔结果不隐式转换成硬件 `bit` 或整数。
- **布局。** `$packed_width(T)` 读取 `bit`、`uint[N]`、`sint[N]`、本地记录、枚举、数组或已绑定载荷的打包宽度，不读取信号。可用 `const W = $packed_width(Frame)` 参与端口和类型构造。让 Frame 字段反过来依赖 W 会报 `E_CONST_CYCLE`。公开参数的默认值求值时还没有本地记录布局；在闭合的 `const fn` 里需要传入实际宽度而非引用外部记录。
- **命名与迁移。** `const fn = 1` 仍声明名为 fn 的常量。`nat`、`bool`、`type` 没有成为全局保留字。新代码用 `$uint_bits` 查数值所需位宽，不能把旧 `$bits` 改作类型或引脚查询。旧版 `1.0.1` 及第 103 阶段候选均早于这一组能力。

## 编译期列表

一组宽度决定多少段、如何切片时，在参数列表末尾写 `const WIDTHS = [5, 6, 5]`。此时 `$len(WIDTHS)` 为 3，`$sum(WIDTHS)` 为 16。第 i 段宽 `$at(WIDTHS, i)` 位，起始位为 `$offset(WIDTHS, i)`。下标从零开始；只有 `$offset` 还允许传入长度，表示结束边界。

[列表](stage-121.md)只保存非负编译期整数，非空、一维、最多 65,536 项。元素按声明顺序求值，能引用先前参数。模块体也能定义列表，但普通端口引用的列表要在签名声明。不可用运行时信号索引列表；运行时按坐标读数用[定长数组](#定长硬件数组)。见[配置驱动的多段拆分](../experiments/stage121/unpack_pixel.xdl)。

**多列一起变化时用记录表。** 例如引脚编号与宽度成对出现，先按编号找到整行，再为每一路增加一位：

```xdl
module columns[
    const PINS = [{id=7, width=3}, {id=9, width=5}],
    const ORDER = [$index(PINS.id, 9), $index(PINS.id, 7)],
    const OUTPUTS = $gather(PINS, ORDER),
    const WIDTHS = $map(OUTPUTS.width, widen)
](out first_width: uint[4], out total_width: uint[4]) {
    const fn widen(w: pos) -> pos { return w + 1 }
    drive first_width = $at(WIDTHS, 0)
    drive total_width = $sum(WIDTHS)
}
```

`$index(列, 值)` 要求恰好一个匹配位置。`ORDER` 为 `[1, 0]`，`$gather` 按该顺序抽取整行，允许删减或重复。`$map` 将本模块的一元整数 `const fn` 应用于每项，得到 `[6, 4]`，两个输出恒为 6 和 10。两种变换都要写在独立的 `const` 初始化式中，不生成硬件查找表。

用[编译期集合变换](stage-139-collections.md)从配置选线：`const P = $range(0, 4)` 给出 0 到 3，`const KEEP = [1, 0, 1, 0]` 后写 `const IDS = $filter(P, KEEP)` 得到 `[0, 2]`。掩码必须是等长的 0/1 整数列，结果不能为空。拼接两段列表或相同字段的记录表用 `$concat(A, B)`。这些运算不生成硬件。

[记录表](stage-131-lists.md)各行字段集相同，值为非负整数，非空且最多 65,536 个单元。`$len(PINS)` 数行，`$at(PINS.width, i)` 从指定列取数。缺字段、查询值重复出现和下标越界分别报 `E_FIELD`、`E_DUP` 和 `E_RANGE`。

## 开发版的参数约束与提示

[模块值参数](stage-158-params.md)可以写 `W: pos = 8`、`N: nat = 0`、`INVERT: bool = false`。正整数适合位宽，非负整数适合可选的生成次数，布尔值可直接控制静态分支。传 `-P N=0 -P INVERT=true` 不会产生运行期开关或零位宽；整数 0 和 1 不能代替布尔量。工程和会话也要传布尔值而非字符串。

类型和 `where` 限制合法域。模块可在端口和硬约束之后标明验证覆盖，例如 `where N <= W @verified(W == 9, N == 8) @verified(W == 13, N == 8)`。同组条件全部成立，组间满足一组即可。数值形参与自然数字面量比较，布尔形参可与 `true`、`false` 比较相等或不等。对 W=26、N=8 会给出 `NOTICE N_UNVERIFIED_PARAMS` 并继续构建。省略属性不产生这类提示。见[完整语法和调用示例](stage-91-parameters.md)。旧版 1.0.1 不识别这个属性。

## Rust 具名数据与参数化结构

[第 52 阶段](stage-52.md)起默认提供下列写法。可运行的[归约器](../examples/native/BlockFold.xdl)把一个输入字分成 N 个 W 位数，按枚举选择最小值、最大值或逐位异或。没有寄存器，反压直接传给上游。命令行用展开后的引脚名。输入 `0xc72` 在默认参数下对应三个数 2、7、12，三种结果依次为 2、12、9。第四个编码未分配，由工程输出故障位和零载荷，即十进制 16。

```sh
cargo build --locked --release
target/release/xdl examples/native/BlockFold.xdl --sim examples/native/short.jsonl
target/release/xdl examples/native/BlockFold.xdl -P N=1 -P W=8 --emit signature
target/release/xdl examples/native/BlockFold.xdl --emit sv
```

模块头可以引用本模块的类型和接口。正文依次写常量、数据声明、接口和组合函数，再写硬件。类型和函数不隐式导入其他模块。以下片段取自同一用法。

### 记录和枚举

```xdl
module Report(in op: Mode, in sample: uint[4], out code: uint[5]) {
    enum Mode { Minimum, Maximum, Xor }
    struct Result { fault: bit, value: uint[4] }
    let ok = enum_valid(op)
    let r: Result = Result(value = ok ? sample : 0, fault = !ok)
    drive code = pack(r)
}
```

- 记录可包含 bit、uint、sint 和先前声明的类型。构造时各字段必须具名且恰好一次。声明顺序从高位到低位，实参顺序不影响布局。用 `r.value` 读取原类型。首版限制嵌套 16 层、展开字段 65,536 个、总宽 1,048,576 位。
- 枚举按声明顺序从 0 编码，取可容纳全部值的最少位数，至少 1 位。用 `Mode.Minimum` 访问。顶层输入或外部逻辑可能给出剩余编码，原位型保留。用 `enum_valid(op)` 显式处理。该谓词不代替复位，也不赋予未知位安全值。
- 赋值、条件两支、相等比较和跨实例传递要求同名、同布局，包含字段名、顺序、嵌套类型与枚举成员。不同类型同宽仍拒绝。`pack` 显式得到 uint，单比特记录也得到 uint[1]。打包后不能再检查原来的身份。具名寄存器用枚举成员或常量字段构造复位值，例如 `reg phase: Mode = Mode.Minimum`。没有隐式整数转枚举。

### 组合纯函数

```xdl
fn checked(v: uint[W], op: Mode) -> Result {
    let ok = enum_valid(op)
    return Result(fault = !ok, value = ok ? v : 0)
}
```

至少一个具名且有类型的形参。按位置传实参。函数体可以用参数、常量、局部类型、局部 `let` 和其他无递归调用，最后返回一个值。禁止捕获模块端口、寄存器或实例，不能改变状态。定义即检查，调用在当前时钟域展开。函数复用源码，多处调用可能复制组合逻辑。输出类型不会反向消除所有位宽歧义。给条件增量先写 `let delta: uint[W] = ok ? 1 : 0`，再写 `return v +% delta`。避免把加法和选择器的先后关系留给综合器猜测。

多种载荷共用一条组合规则时，定义[局部泛型函数](stage-139-functions.md)。值实参按位置传入，带类型的输入可[唯一推导函数的类型实参](stage-145.md)。有歧义时按名显式指定。模块类型实参仍须显式指定。`T` 只代表整体值；函数不能猜测字段。同宽的另一种记录也不能替代 `Reading`。

```xdl
fn hold[T: type](take: bit, fresh: T, prior: T) -> T {
    return take ? fresh : prior
}
```

[测量记录器](../experiments/through142/measurement/after/meter.xdl)用 `hold[T = Reading](capture, update, latest)` 选择记录，用 `hold[T = uint[3]](capture & cal.clipped, cfg.tag, alarm)` 保留告警标签。状态在调用方的 `next` 中更新。

读取函数返回的记录字段，先用 `let r = checked(v, op)` 绑定结果，再写 `r.value`。1.0.1 不接受 `checked(v, op).value`。参见[有嵌套记录的完整例子](../experiments/stage91/types/Fold.xdl)。跨模块的补码比较可用[具名记录限制实参](stage-95-packed.md)，在需要位串时再显式 `pack`。

同一数值规则需要适配不同宽度时，可写 `fn plus[T: type(int)](a: T, b: T) -> auto { return a +& b }`。两个输入必须同型，结果保留符号并多一位。用 `plus[T = uint[3]](0, 0)` 消除无类型字面量的歧义。两个实参同符号但可不同宽时，为它们分别声明数值类型形参，用 `mul(a, b)` 求全积。见[公开对照](stage-145-public.md)。

### 静态生成和索引

```xdl
for i in N {
    let lane[i] = slice(src.data, W * (i + 1) - 1, W * i)
    if i == 0 {
        let acc[i] = lane[i]
    } else {
        let acc[i] = combine(acc[i - 1], lane[i], mode)
    }
}
```

`for i in N` 依次取 0 到 N−1。零次不展开。静态 `if` 可使用编译期比较、布尔参数或返回布尔值的常量函数，只展开所选分支，未选段仍须通过语法检查。上例首项不会求值 `i - 1`。运行期选择用 `?`。块中可以生成 `let`、`inst`、`connect` 和嵌套静态块。每个坐标按定义顺序解析，索引可多维。见[相邻实例](../experiments/stage52hold/native/Peak.xdl)与[静态计数树](../experiments/stdlib/native/README.md)。

生成集合的索引和 `bit_at(x, i)` 的下标都必须在展开时确定。对 `uint[W]` 信号 x 按硬件输入 k 动态选位，用 `bit_at(shr(x, k), 0)`。已知的 k 达到或超过 W 时结果为零。要区分越界与选中零位，用[标准库的 select_range](../stdlib/README.md#从一字中读出动态位段)同时取得数据与有效信号。整字选路可用 [coding.mux](../stdlib/README.md#按编号选择一路)。有状态存储见[RAM 和 FIFO](storage.md)。

生成保留源模板行和各维坐标，IR 中的 `lane$gen$2` 对应 `lane[2]`。生成嵌套与索引维度各至多 16，展开预算还检查 65,536 次迭代、65,536 个绑定、表达式节点和文本总量。循环不增加时钟周期，串行依赖可能产生[过长的组合链](stage-52public.md)。

同宽 `uint` 可用 [`unpack(Item, raw)`](stage-137-values.md) 按本模块具体记录布局解包。它保持保留码和未知位，不替你验证协议。对记录或数组用 `Item.zero`、`Grid.zero` 取得全零位型。枚举的 `Mode.zero` 仍只表示名为 `zero` 的成员，其编码由声明顺序决定。

### 定长硬件数组

```xdl
module lookup(in raw: uint[24], in row: uint[1], in col: uint[2],
              out value: sint[4], out present: bit) {
    array Grid[2, 3]: sint[4]
    let cells = Grid(raw)
    drive value = cells[row][col]
    drive present = in_bounds(cells, row, col)
}
```

数组在常量之后、接口之前声明。1～16 个正整数维度，元素可为基础字、记录、枚举、具名数组或显式类型形参。右侧维度连续，零坐标在最低位。跨模块检查名称、形状和元素类型。`Grid(raw)` 从同宽 `uint` 显式构造，`pack(cells)` 显式丢弃形状。数组本身不是 RAM，不自动产生寄存器或读周期。

需给出每一维的坐标。静态越界报 `E_RANGE`；动态下标用 `uint`，确定越界时读零、更新保持原数组。用 `in_bounds` 区别有效零与非法坐标。例如第 0 行第 3 列无效，不指向下一行。

```xdl
module patch(in a: Cell, in b: Cell, in index: uint[2],
             out updated: Row, out valid: bit) {
    struct Cell { valid: bit, value: uint[3] }
    array Row[3]: Cell
    let row = array_of(Row, a, a, a)
    let result = array_set(row, index, b)
    drive updated = result
    drive valid = result[index].valid
}
```

- `array_collect(Row, lane)` 将已经展开的 `let lane[i]` 按目标数组的坐标收齐。二维时用 `let lane[r][c]`；要求所有坐标恰好出现一次、元素类型匹配、没有多余坐标。第一个元素在最低位，顺序与循环嵌套的书写顺序无关。只构造值，保存它仍要写 `next`。见[按坐标收集](stage-144-public.md)。
- [`array_map(Target, source, f)` 和 `array_reduce(source, g)`](stage-145.md#展开定长数组)分别对每项调用一元函数、按相邻坐标两两归约。前者保持形状，后者的二元函数必须返回同型元素。奇数个元素时末项直接进入下一层，不能假设等于从左到右依次计算。
- `array_of` 从低位开始按坐标递增逐项构造；`array_set` 返回新数组。例中 `index=1` 时结果从低到高为 `[a, b, a]`，`index=3` 时仍为 `[a, a, a]` 且 `valid=0`。地址含未知位时，可能命中的元素按位合并新旧值，相同的已知位保留。动态更新产生译码和选择逻辑，不自动仲裁。链式更新同一坐标时后者优先，写入寄存器仍只用一条 `next`。
- 上面的二维 `Grid` 若另声明 `array Pair[2]: sint[4]` 和 `array Columns[3, 2]: sint[4]`，则 `array_slice(Pair, cells, 1, 1)` 取第 1 行第 1、2 列，`array_permute(Columns, cells, 1, 0)` 交换两轴。切片每轴给一个静态起点，降维时固定前几轴；换轴时每个轴号恰好出现一次。二者都检查结果形状、边界和元素身份，硬件只需接线。见[构造与更新](stage-130.md)和[选择器与未知位](stage-114.md)。

### 显式传入载荷类型

```xdl
module choose[T: type](in pick_b: bit, in a: T, in b: T, out data: T) {
    drive data = pick_b ? b : a
}
```

在声明了记录、枚举或数组的调用方写 `inst u = choose[T = Packet](pick_b = sel, a = first, b = second)`。也可以直接传 `bit`、`uint[W]`、`sint[W]`，或把已绑定的形参向下转传，例如 `choose[T = T]`。多个形参逐个具名绑定，例如 [`tagged_word[Tag = Axis, Value = sint[W]]`](stage-131-types.md)。没有默认类型。

- `T: type` 接受任意上述载荷，`T: type(word)` 只接受三种基础字。还可指定单一类别：`type(bit)`、`type(uint)`、`type(sint)`、`type(struct)`、`type(enum)` 或 `type(array)`。类别不符报 `E_CONSTRAINT`。时钟、复位和接口本身不是载荷。
- 形参在通用模块内仍不透明。可以传递、寄存、按相等性比较、用作本地数组的元素或显式打包。用 `T.zero` 表示全零位型，用 `$packed_width(T)` 查询宽度。不能读调用方的字段、枚举成员或数组坐标，即使限定为 `type(sint)` 也不开放算术。回到调用方时保留实际类型，包括符号和嵌套布局。
- 两端必须同型时用同一个形参。`where $packed_width(A) == $packed_width(B)` 只约束位数，不能让两个独立形参彼此赋值。

顶层 `-P` 只接收数值。单纯改字宽仍用正整数参数。见[跨层级特化与恢复](stage-115.md)和[同一个槽保存整帧或单个读数](../examples/sampling/README.md)。

### 方向接口

```xdl
module LinkPass[W: pos = 8](sink src: Link, source dst: Link) {
    interface Link { out valid: bit, out data: uint[W], in ready: bit }
    connect src -> dst
}
```

接口从 `source` 角度声明方向，`sink` 逐字段反转。数据字段可用 `bit`、`uint`、`sint`，也可用[本地记录、枚举、定长数组及显式载荷形参](stage-125.md)。时钟和复位单列，域名可标在整个端点上。内部使用 `src.data`。逐脚实参和驱动仍可单独使用。实际输入引脚为 `src_data`，签名和网表映射的 `interface_pins` 保留声明与方向。扁平名冲突会报错。接口本身不提供缓存、握手、跨域同步或同向同宽字段错接保护。等待期间的稳定性仍由协议和验证负责。可用[接线检查](stage-126-wiring.md)验证端点和中间量来源，用 [`verify`](#沿前和沿后验证) 检查有界响应。

例如在 `module slot[T: type]` 内声明 `interface Link { out item: T, out valid: bit, in ready: bit }`，在调用方声明对应字段为 `out item: Packet`，例化时写 `slot[T = Packet]`。无需把 `Packet` 的字段搬进通用模块。反向字段也可以是具名数据。一个字段仍只产生一个物理引脚，不增加状态。见[完整队列](../experiments/stage125/public/queue/README.md)及[带类型的流控组件](stage-126.md)。

多时钟实例按[端点映射后的实际域](stage-140-connect.md)连接。比如实例声明在发送域，而其输出端和下游都在接收域，`connect` 就写在接收域。跨域必须由显式的跨域电路完成。

在组合块或 `sync` 的绑定区写 [`connect`](stage-116.md)，放在写口、`next` 和 `drive` 前。左端是本模块的 `sink` 或直接子实例的 `source`，右端相反。按字段名、方向、类型和位宽严格配对，不要求接口局部名或接口字段声明顺序相同。具名数据本身必须同名且递归布局相同，记录字段或枚举成员换序、数组维度改变会报 `E_TYPE`。示例中 `valid` 和 `data` 向右，`ready` 向左。不能再重复驱动任一接收脚。需要变宽、重排、掩码时用显式逐脚转换。对同型通道用[来源与事务检查](stage-118.md)核对交付语义。

## 沿前和沿后验证

把 `verify` 放在模块内所有硬件块之后。下例输出是输入延迟一拍的值，沿前比较上一拍的请求；若改为沿后检查，应直接比较本拍的 `req`。

```xdl
module receiver(in clk: clock, in rst: bit, in req: bit, out ack: bit) {
    sync rising(clk) reset high(rst) {
        reg accepted: bit = 0
        next accepted = req
        drive ack = accepted
    }
    verify rising(clk) before reset high(rst) {
        assert saved: ack == past(req, 1)
        assert reply: ack when req within 1
        cover seen: req
    }
}
```

保存为 `receiver.xdl`。以下三拍依次复位、发起、应答。`--verify` 的激励每行只给出 `inputs`，不能混入 `expect`。

```sh
xdl receiver.xdl --verify --sim - <<'JSON'
{"inputs":{"rst":1,"req":0}}
{"inputs":{"rst":0,"req":1}}
{"inputs":{"rst":0,"req":0}}
JSON
```

两条断言均为 `bounded_pass`，覆盖项为 `covered`。把 `next accepted = req` 改成 `next accepted = 0` 再运行：首错在第 3 拍沿前，`saved` 读到 `ack=0`、`past(req, 1)=1`。

- **采样。** `rising`、`falling` 或 `both` 与硬件域匹配。`before` 在提交前采样，`after` 在提交后采样。`reset high(rst)` 或 `reset low(rst_n)` 跟随该域的复位和释放，复位清除历史和待决检查。`reset none` 表示监测器不屏蔽复位。多时钟用 `--events` 传各时钟电平。
- **条件。** 在 `reset` 声明后可依次写 `enable(run) cancel(flush) require(power)`，各自可省略，只读当前值。取消优先于暂停，清除历史和待决检查；暂停冻结历史与期限；使能时前提丢失记为假设失败。
- **历史。** 规则中 `past(x, n)` 取同一块前 n 个有效样本的具名信号，n 为 1～4,096 的编译期常量。`stable(x)` 比较当前值与上一有效值。历史不足记为预热。
- **检查。** `assert` 检查设计，`assume` 检查环境前提而不跳过其他断言，`cover` 记录命中。规则名在模块内唯一。`when` 触发，省略则每个有效样本都检查。`within N` 要求有触发条件，允许从触发当拍到随后 N 个有效样本内命中，N 为 0～4,096 的编译期常量，省略时只看当拍。一个应答可满足多个窗口，不保证逐笔交付。
- **结果。** `--emit verification` 导出独立的[验证 IR](stage-127.md)，不增加交付电路。运行 `--verify` 时查看 JSON 中各条规则的状态、`first` 和 `replay`。断言或假设失败返回 1，未知或轨迹截断返回 2；未触发、取消和未覆盖可以返回 0，不能仅按退出码判定规则已经验证。

## 有符号硬件字

负数需要参与比较或宽加时，用 `sint[W]` 明确补码语义。输入、寄存器、记录、函数与端口都保留类型。以下两个输入位型为 7 和 1 时，乘积是 −1，`positive` 为 0，`raw` 为 31。

```xdl
module polarity(in sample: sint[3], in gain: sint[2],
                out positive: bit, out raw: uint[5]) {
    let product = smul(sample, gain)
    drive positive = product > 0
    drive raw = as_uint(product)
}
```

- W 必须为正。`let bias: sint[3] = -4` 合法，4 或 −5 越界；一位补码只有 −1 和 0。负字面量不改变参数和位宽的自然数规则。仿真输入输出仍传非负位型。
- `as_sint(u)`、`as_uint(s)` 等宽重解，不能隐式改变符号或位宽。要保留非负值，先在高位补零。定宽字比较与加减要求同宽同号。`+%`、`-%` 回绕，`+&` 的补码和多一位。
- `slice`、`cat`、`repeat` 和 `pack` 返回 `uint`。[RAM](storage.md#ram-端口与冲突) 可直接保存 `sint`；只有与无符号位串交接时才需要显式转换。详见[运算表、名称兼容和迁移](stage-104.md)与[签名及 IR 格式](stage-104-tools.md)。

## Rust 定宽位操作

`shl(x,k)` 左移，`shr(x,k)` 逻辑右移，`sar(x,k)` 按原符号位填充右移。三者都接受定宽 uint。`shl` 和 `sar` 也接受 sint，结果同宽同类型。sint 做逻辑右移前须先用 `as_uint`。k 是硬件 uint 或编译期自然数。完整距离达到字宽后全部填充。需要截取低位时调用方显式切片。`repeat(x,N)` 将硬件 bit、uint 或 sint 拼接 N 份，N 必须是编译期正整数，结果为 uint。四个名字仍可作普通标识符。见[四轮验证及硬件取舍](stage-48.md)。

```xdl
module Align[W: pos = 8](in data: uint[W], in distance: uint[$uint_bits(W)],
    in enable: bit, out aligned: uint[W]) {
    let mask = repeat(enable, W)
    drive aligned = sar(data, distance) & mask
}
```

## Rust 定宽全积

`umul(a,b)` 将两个输入解释为无符号数，`smul(a,b)` 将两个输入分别按自己的最高位解释为补码。两者都要求已定宽的硬件字，位宽 A、B 可以不同。两个 `sint` 只可用 `smul`，得到 `sint[A+B]`。两个 `uint` 使用任一运算都得到 `uint[A+B]`；此时补码解释仅用于这次乘法，后续比较仍按无符号数处理。不能直接混用两种类型。例如，3 位的 7 与 5 位的 2 用 `smul` 得到 8 位的 254，即 −2 的位型。混合符号时先给无符号一侧补一个高位零，用 `as_sint` 重解后再和另一侧的 `sint` 相乘。

```xdl
module Gain(in sample: uint[12], out product: uint[20]) {
    let gain: uint[8] = 155
    drive product = smul(sample, gain)
}
```

此例系数为 −101。裸常量没有操作数宽度，`smul(sample,155)` 会报错。`*` 仍用于静态求值。两个内置名仍可用作普通标识符。见[四轮证据和目标选择](stage-50.md)以及[结合移位与标准库的完整示例](../examples/word_view/ProductView.xdl)。

[Rust 默认特性](../Cargo.toml)为 `local-types`、`word-ops`、`full-product`、`native` 和 `reset-budgets`。`native` 同时启用 `named-data`、`pure-functions`、`static-generate` 和 `interfaces`。`reset-budgets` 启用[同步复位预算](stage-63.md#试用)。用 `--no-default-features` 对照旧入口，分别加 `--features` 启用子集。旧开关 `experimental-local-types`、`experimental-word-ops` 和 `experimental-product` 仍可用。

## 从分频 Blink 看差别

以下是[50 MHz 到 2 Hz 的 Blink](../examples/blink/compare/Blink.xdl)。[早期 next 版本](../examples/blink/next.xdl)仍用旧式函数，默认 1 Hz。模块声明中的两个正整数在展开时求值，端口传输的是电路信号。

```xdl
module Blink[CLK_HZ: pos = 50_000_000, BLINK_HZ: pos = 2](
    in clk: clock, in rst: bit, out led: bit
) {
    const HALF = CLK_HZ / (2 * BLINK_HZ)

    sync rising(clk) reset high(rst) {
        reg count: uint[$uint_bits(HALF - 1)] = 0
        reg lit: bit = 0
        let tick = count == HALF - 1

        next count = tick ? 0 : count +% 1
        next lit = tick ? !lit : lit
        drive led = lit
    }
}
```

输入时钟是唯一时钟。同步高有效复位把两个寄存器清零。解除复位后，每经过 HALF 个上升沿翻转一次 LED，完整亮灭周期要两次翻转。上例 HALF 为 12,500,000，计数器宽 24 位。若 HALF 为 1，每拍翻转，计数器仍有一位。无法整除、频率为零或负数会在生成 RTL 前报错。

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

时序预算可以写在顶层 `timing` 块或外部 `.xdlt` 文件里。同步复位例如 `reset rst relative rising(clk) min 100ps max 0.2ns`，要求使用实际控制域的主钟与有效沿。详见[约束语法和使用范围](timing.md#同步复位的输入预算)。

以下是三种方案评测时使用的单域子集。历史文法中的正整数参数和分段语句顺序不限制当前 Rust 实现，现行规则见[模块值参数](#开发版的参数约束与提示)和[独立语句](#在当前程序上查语法)。新增的正负沿、同一状态双沿仿真、高低电平锁存、具名域、复位与电平同步器见[时钟设计与可运行样例](clocking.md)。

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

- 参数支持通过 `-P 名称=正整数` 覆盖。先声明再引用。常量表达式及旧式调用见[编译期运算](#编译期运算)。
- `let` 绑定组合表达式，不引入状态。表达式能读输入、常量、旧寄存器值和前面的绑定。不能把时钟当成数据，不能读输出或正在更新的下一拍值。此处的单域简写只允许一个时钟输入。
- `bit` 表示逻辑位，`uint[W]` 表示无符号向量，W 必须为正。即使 W 为 1，二者也有不同类型。字面量由目标或另一操作数确定类型，超界报错。没有隐式窄化。没有足够类型信息的表达式需改为常量或提供有类型的操作数。
- 组合条件需要 `bit`，两分支类型一致。优先级由高到低为 `!`、乘除类（`*`、`/`）、加减类、比较类、`&`、`^`、`|`、`?:`。三元条件右结合。位运算和比较的两侧类型一致。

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

开发版支持定长数组动态索引、有符号字、显式独立读写时钟和跨域队列。仍须显式设计状态更新、握手与调度；逐位未知值不等于完整的四态语义。现有[输出器](compiler-evaluation.md#第四阶段输出规划)支持两种 RTL、字级 RTLIL 和通用门网表。解释仿真和可选的 [LLVM ORC](stage-7d3.md) 共用同一 `xdl` 入口。
