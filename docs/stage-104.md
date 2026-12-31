# 第 104 阶段　让补码全积保留符号

**输入代表补码数，输出还要参与比较时，直接用 `sint[W]`。** 例如下面的三位输入 `111` 和两位输入 `01` 表示 −1 和 1。两种写法的五位积都是 `11111`，但 `sint[5]` 将它与零比较时得到假，原有 `uint[5]` 比较仍得到真。

```xumi
module polarity(in sample: sint[3], in gain: sint[2],
                out positive: bit, out raw: uint[5]) {
    let product = smul(sample, gain)
    drive positive = product > 0
    drive raw = as_uint(product)
}
```

旧工程可保留[看符号位或调用普通比较组件](stage-95-signed.md)的写法。接入只传位串的现有模块时，在读入口用 `as_sint(word)` 明确解释，在写出口用 `as_uint(value)` 交回位串。若来源实际是非负整数，先补一个最高位零再解释，否则上半区会变为负数。

## 转换与运算

| 输入或操作 | 结果与检查 |
| --- | --- |
| `let x: sint[3] = -4` | 十进制字面量按目标宽度检查，范围 −2^(W−1) 至 2^(W−1)−1。三位的 4 或 −5 报 `E_RANGE`。一位只有 −1 和 0。负号仅用于负整数字面量，位宽、参数和编译期运算仍为自然数 |
| `as_sint(u)`、`as_uint(s)` | 仅在两个相反符号的硬件字类型间等宽重解。不能改变宽度、转换无宽度常量或直接转换 `bit` |
| 比较、按位运算、三元选择 | 硬件字须同号同宽。比较结果为 `bit`，有序比较遵循数值顺序。按位运算和选择保留原类型 |
| `+%`、`-%`、`+&` | 两个 W 位补码数回绕加减仍为 `sint[W]`，宽加先分别复制符号位，结果为 `sint[W+1]`。不自动饱和 |
| `smul(a,b)` | 两个 `sint` 输入返回 `sint[A+B]`。两个 `uint` 输入继续按各自最高位求补码积并返回 `uint[A+B]`。混用报 `E_TYPE`；`umul` 只收 `uint` |
| `shl`、`sar`、`shr` | 左移和算术右移保持类型与位宽。逻辑右移先用 `as_uint`。移位量是自然数或 `uint` |
| 扩展、截断与打包 | `as_sint(cat(bit_at(x,W-1),x))` 符号扩一位。用 `slice` 明确截取，`slice`、`cat`、`repeat` 和 `pack` 返回 `uint`。舍入、饱和及先后顺序见[量化调用](../experiments/stage104/scale.xum) |
| 实例、记录、组合函数、接口与寄存器 | 类型身份传过连接与状态边界。负复位值同样检查范围。`$packed_width(sint[W])` 为 W。RAM 仍存 `uint`，读写两侧需显式重解 |

`sint` 只在类型位置紧跟方括号时表示内建类型。[旧模块](../experiments/stage95/signed/plain/Names.xum)的同名记录与用户函数保持原义。要在该模块引入 `sint[W]` 时，先把与 `as_sint` 或 `as_uint` 同名的记录、枚举、常量函数、组合函数及其调用改名；否则在声明处报 `E_NAME`。同类型端点整组互换仍要靠工程检查。

## 旧工程与检查工具

冻结修订 `b2a5c61f` 沿用原有位运算 IR 和仿真采样格式。外部引脚、仿真输入与输出、复位编码和 IR 常量均传非负位型。含 `sint` 数据的定义、签名和工程分别使用 `xumi-ir-v2`、`xumi-signature-v2`、`xumi-project-v2`。工程内逐个定义读取版本，无符号子模块仍发 v1。[工具兼容复核](stage-104-tools.md)覆盖记录编解码、接线和追溯。

[范围工具](../experiments/stage104/ranges.py)读取同一份旧乘法源码时，新旧程序输出的 v1 图完全相同。对 3×2 位全积穷举 32 组，若将结果缩成四位，旧位型有 10 组超出 0…15，有符号值仅一组超出 −8…7（−4 × −2 = 8）。对两个三位补码数穷举 64 组，宽加结果 −8…6，无溢出；原宽回绕加检出 16 次越界。旧图仍可用 `--signed` 显式选择补码分析。

## 采用依据与复测

1. [最小正反例](../tests/signed_words.rs)穷举 1 至 5 位同宽输入，另查负常量、位串、重名、布局与复位。旧的语法提示测试漏列 `sint`，在 `d29efade` 修正期望，错误码和位置不变。
2. [控制器与定点流水公开对照](stage-104-public.md)用独立整数和有理数预期复查四种输出、综合、热编辑与撤销。保留了首版将零写在不同侧造成的未知位差异及修复后的保守结果。单个补码值受 1,048,576 位预算约束，实测输入最大为 129 位。
3. [预登记](../experiments/iteration/README.md)为 `77f902d1`。[双向流量核算](stage-104-hold.md)比较两种写法，各 2,017 拍。误把补码修正量转为等宽无符号数再接入子模块，在父模块实参处报 `E_TYPE`。
4. [独立配对修改](stage-104-hold.md#修改一个选择器比较两份首稿的代价)两份首稿各通过 5,936 拍。此前公开的旧修改题不计入本轮，单份作答不能推断一般生产率。

可选 ORC 在 1、3、17、65 位控制器和两档乘加上核对 73,868 组。129 位在子模块 `multiply.xum:2:8` 返回 `E_TARGET`，超过 ORC 单值 128 位限制，需选解释器。此处不推断吞吐或器件时序。

按[公开复测说明](../experiments/stage104/README.md)准备基线和候选，再从仓库根执行：

```sh
cargo test --locked --test signed_words --test syntax_regressions
python3 -m experiments.stage104.ranges target/iteration-base target/release/xumi
```

若本机有 LLVM 21，另在独立目标目录用 `--features llvm-orc` 构建同一修订，在第二条命令末尾加 `--orc "$jit"`，其中 `jit` 指向启用了 ORC 的程序。
