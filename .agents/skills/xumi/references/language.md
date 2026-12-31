# 从硬件意图选写法

下列命令从技能根执行，`x` 为编译器绝对路径。

## 拼接与算术

[加法器](../assets/adder/adder.xum)先得到 W+1 位结果，再显式拆出低 W 位和进位。默认 W=4：15 + 1 的低四位是 0，进位为 1，拼回后是 16。

```sh
"$x" assets/adder/adder.xum --sim assets/adder/test.jsonl
```

- `bit` 和 `uint[1]` 不互换；`uint[W]` 和 `sint[W]` 也不互换。按位重解释用 `as_sint` / `as_uint`，它们不扩位、不做饱和。位移写 `shl`、`shr`、`sar`，不用 `<<` 或 `>>`。
- 硬件减法 `-%` 回绕；`umul` 或 `smul` 作全积，两输入宽度之和是结果宽度。带符号计算见[补码乘法](../assets/signed/lib/local/product.xum)。硬件字相乘不能直接写常量运算符 `*`。
- 两个常量没有能推断的硬件宽度。按目标标明 `let delta: uint[W] = en ? 1 : 0`，再用 `count +% delta`。裸常量算术在展开时求值。`$uint_bits(N - 1)` 是表示 0…N−1 所需的宽度，要求 N 为正。

`!` 只接受 `bit`；多位字不用 `~`。给 `uint[W]` 的每一位取反可用同宽异或。算术右移保留原来的符号位。例如 8 位补码 −6（250）右移一位得到 −3（253），把同一输入逐位取反得到 5：

```xumi
module word_ops[W: pos = 8](in d: uint[W], out inverted: uint[W], out half: sint[W]) {
    let one: bit = 1
    drive inverted = d ^ repeat(one, W)
    drive half = sar(as_sint(d), 1)
}
```

补码缩位时，可以先检查被丢弃的高位是否都是保留符号位的扩展。对照全宽上下界比较，按实际输出比较组合单元和路径；两者代价未必相同。

## 参数、命名与数组

`low` 和 `high` 是复位极性关键字。上下界可取 `lower_limit`、`upper_limit`；`step`、`state`、`send`、`accept` 等改用描述实际动作的名字。报 `E_NAME` 时先区分保留字和未声明的引用。采用建议的新名字时同步改引用；改公开引脚要核对所有调用者。

组合模块可以直接在模块体里写静态 `if`。如果当前模块使用 `sync`，就把这组局部绑定放到所属同步块里；不要在模块级写完组合主体后再另起同步块。

例如需要用一个参数决定是否保留采样结果：寄存器放在 `sync` 开头，分支给局部值绑定同型结果。硬件使能用 `en ? d : saved`，没有内建 `mux()`。关闭时输出恒零，实际状态是否被消除要查综合结果。

```xumi
module optional_sample[KEEP: bool = true](
    in clk: clock, in rst: bit, in en: bit, in d: uint[8], out q: uint[8]
) {
    sync rising(clk) reset high(rst) {
        reg saved: uint[8] = 0
        if KEEP { let result = saved } else { let result: uint[8] = 0 }
        next saved = en ? d : saved
        drive q = result
    }
}
```

技能首页的 `tag_word` 给 4 位输入 9 加最高位标志，结果为 25；传 `-P MARK=false` 时仍输出 5 位，值为 9。下面的 `pick` 展示怎样约束下标：

```xumi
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

[并行选通](../assets/lanes/lanes.xum)先按掩码清零，再按参数选择是否反序。输入 228 按每两位拆分，从低到高为 0、1、2、3；掩码 10 保留第 1、3 项，直接输出 196，反序为 19。

```sh
"$x" assets/lanes/lanes.xum --sim assets/lanes/test.jsonl
"$x" assets/lanes/lanes.xum -P REVERSE=true --sim assets/lanes/reverse.jsonl
```

`for i in N` 展开 0 到 N−1，不增加拍数。用 `let item[i] = …` 定义静态集合，`array_collect(Row, item)` 按坐标组成硬件数组。数组可用 `row[i]`，生成集合下标和 `bit_at` 下标必须是编译期值。对硬件整数动态选位写 `bit_at(shr(word, k), 0)`，需要区分越界时再给出有效位。

`pack(v)` 转成位串。还原记录用 `unpack(Header, raw)`，还原数组用 `Row(raw)`，位宽必须匹配。记录的首字段在高位，数组的第 0 项在低位；用 `"$x" explain unpack` 看同一个 4 位输入的两种解释。
