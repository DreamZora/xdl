# 从硬件意图选写法

以下命令从技能根目录执行，`x` 是目标程序。每个示例都有独立预期；改参数前先检查对应的向量是否也要变。

## 拼接与算术

[加法器](../assets/adder/adder.xdl)先得到 W+1 位结果，再显式拆出低 W 位和进位。默认 W=4：15 + 1 的低四位是 0，进位为 1，拼回后是 16。

```sh
"$x" assets/adder/adder.xdl --sim assets/adder/test.jsonl
```

- `bit` 和 `uint[1]` 不互换；`uint[W]` 和 `sint[W]` 也不互换。按位重解释用 `as_sint` / `as_uint`，它们不扩位、不做饱和。位移写 `shl`、`shr`、`sar`，不用 `<<` 或 `>>`。
- 硬件减法 `-%` 回绕；`umul` 或 `smul` 作全积，两输入宽度之和是结果宽度。带符号计算见[补码乘法](../assets/signed/lib/local/product.xdl)。硬件字相乘不能直接写常量运算符 `*`。
- 两个常量没有能推断的硬件宽度。按目标标明 `let delta: uint[W] = en ? 1 : 0`，再用 `count +% delta`。裸常量算术在展开时求值。`$uint_bits(N - 1)` 是表示 0…N−1 所需的宽度，要求 N 为正。

## 模块参数和数组

```xdl
module pick[W: pos = 8, INDEX: nat = 0, LAST: bool = false](
    in data: uint[W], out q: bit
) where INDEX < W {
    if LAST {
        let selected = bit_at(data, W - 1)
    } else {
        let selected = bit_at(data, INDEX)
    }
    drive q = selected
}
```

`where` 只表达真实的合法性条件。已测范围可用 `@verified` 标注；合法但未覆盖时记录 `N_UNVERIFIED_PARAMS`，不要缩小可用域。派生值放在形参表末尾的 `const`，不允许调用者覆盖。模块内 `const fn` 在展开时计算，普通 `fn` 表示组合逻辑。零次生成合法，零位宽不合法。

[并行选通](../assets/lanes/lanes.xdl)先按掩码清零，再按参数选择是否反序。输入 228 按每两位拆分，从低到高为 0、1、2、3；掩码 10 保留第 1、3 项，直接输出 196，反序为 19。

```sh
"$x" assets/lanes/lanes.xdl --sim assets/lanes/test.jsonl
"$x" assets/lanes/lanes.xdl -P REVERSE=true --sim assets/lanes/reverse.jsonl
```

`for i in N` 展开 0 到 N−1，不增加拍数。用 `let item[i] = …` 定义静态集合，`array_collect(Row, item)` 按坐标组成硬件数组。数组可用 `row[i]`，生成集合下标和 `bit_at` 下标必须是编译期值。对硬件整数动态选位写 `bit_at(shr(word, k), 0)`，需要区分越界时再给出有效位。

`pack(v)` 转成位串。还原记录用 `unpack(Header, raw)`，还原数组用 `Row(raw)`，位宽必须匹配。记录的首字段在高位，数组的第 0 项在低位；用 `"$x" explain unpack` 看同一个 4 位输入的两种解释。

## 边沿、使能与存储

[分频灯](../assets/blink/blink.xdl)用 `CLK_HZ / (2 * BLINK_HZ)` 算半周期。括号决定分母；精确相除不会生成硬件除法器。用比较结果作使能，不把翻转的 LED 当新时钟。`sync rising(clk) reset high(rst)` 中同步复位优先于普通更新；下降沿可写 `falling(clk)`。

```sh
"$x" assets/ram/masked_store.xdl --sim assets/ram/masked_store.jsonl
"$x" assets/crossing/alarm_bridge.xdl --events assets/crossing/alarm_bridge.jsonl
```

- [掩码 RAM](../assets/ram/masked_store.xdl)：第 3 拍同址读写，`read_old` 返回 171，低半字写入后第 4 拍读出 166。停读保持，复位清读寄存器，不擦除 RAM。不要把未写存储当成零。若切到 `read_new`，同址结果及端口代价要重新验。
- [双钟报警](../assets/crossing/alarm_bridge.xdl)：源域上升沿锁存报警，目标域下降沿同步。低有效异步断言，各域独立同步释放。事件 7 的同时沿仍采旧值，事件 12 灯亮，事件 13 无沿复位熄灭。这里同步的是持续电平；脉冲、跨域多位数据须改用握手或异步队列，不能逐位套 `sync_level`。
- `@period(20ns)` 是时序约束，不是仿真时钟发生器。具名域用 `@域名` 标注端口。多钟、异步复位、部分未知值按[显式事件](debug.md)验证。
