# 第 158 阶段：直接表达零次展开和布尔配置

若只想增加可选的邻居数量，就让调用方传数量本身。若只想开关反相，就用布尔量。[八位加法示例](../experiments/stage158params/count.xum)按 256 回绕，`N=0` 时完全跳过加法，`INVERT=false` 时不接反相器。

```xumi
module count[N: nat = 0, INVERT: bool = false](
    in d: uint[8], out q: uint[8]
) {
    let row[0] = d
    for i in N {
        let row[i + 1] = row[i] +% 1
    }
    if INVERT {
        let result = row[N] ^ 255
    } else {
        let result = row[N]
    }
    drive q = result
}
```

从仓库根运行。第一行应得到 252、0、255、253。第二行输出默认配置的 `parameters` 和 `parameter_types`。

```sh
x=target/release/xumi
p=experiments/stage158params
"$x" "$p/count.xum" -P N=3 -P INVERT=true --sim "$p/input.jsonl"
"$x" "$p/count.xum" --emit signature
```

## 什么值可以传入

| 类型 | 合法值 | 适合表达 |
| --- | --- | --- |
| `pos` | 正整数，默认值和覆盖值都必须大于零 | 字宽、非空的总路数 |
| `nat` | 非负整数，允许零 | 附加路数、可跳过的生成次数；作为实际位宽或存储深度时仍须为正 |
| `bool` | `true`、`false`、比较结果、布尔参数、返回布尔值的常量函数 | 选择硬件结构、启用选项，不生成运行时配置端口 |

- 子实例写 `inst u = count[N = EXTRA, INVERT = !ACTIVE_HIGH](d = pixel)`。调用方的值先在本地求值，再核对被调模块的形参。可在后面的参数默认值中使用先前的参数，例如 `[N: nat = 0, ON: bool = N != 0]`。派生常量仍不得覆盖。
- 对布尔量可取反、判断相等或不等。静态 `if` 根据条件只展开选中分支；`where` 仍要求比较，例如 `where ON == true`。只想标记覆盖范围可写 `@verified(N == 0, ON == false)`。超出覆盖范围的合法组合触发提示，不拒绝。
- `bool` 与 0、1 不能互换。给布尔参数传 `1` 或给计数传 `false` 报 `E_PARAM`。不能以布尔参数直接驱动硬件 `bit`。需要常量位时，显式使用静态分支选出有类型的 0 或 1。需要数值时可定义 `const fn count_if(on: bool) -> nat { return on ? 1 : 0 }`。
- `true`、`false` 不加入全局保留字。已有同名数值参数或局部量按原绑定解析。常量函数只读取自己的形参和局部变量；模块的布尔开关必须显式传入，不能隐式捕获。

## 一次修改如何跨越工程与会话

- [工程清单](../experiments/stage158params/xumi.toml)写 `params = { N=3, INVERT=true }`；两种会话都用 `"params":{"N":3,"INVERT":true}`。不要把布尔值写成字符串。V1 的整数字面量仍保留任意精度，TOML 沿用原整数范围。
- 旧版在读取文件前就将布尔实参判为 `E_REQUEST`。现在布尔量属于合法请求，路径不存在报告 `E_IO`；文件存在而传给了 `pos` 或 `nat` 时，展开报告 `E_PARAM` 及参数位置。重复键、数组、小数和字符串仍然在读取工程前拒绝。
- 含新值参数的模块签名增加 `parameter_types`。布尔量在参数映射、来源、诊断及缓存匹配中保留原类型。子定义名如 `count$N$0$INVERT$true`；分析程序应读取参数映射，不反向猜测名称。独立的 `rtl_ip` 外部整数参数合同不接收隐式布尔转整数。
- Rust 数字调用继续使用 `compile` 和 `Project::build_with_libraries`。含开关时用 `compile_configured`、`Project::build_configured` 或借用版 `build_configured_ref`。在 `xumi::Parameters` 中按 `Parameter::Natural(n)`、`Parameter::Bool(b)` 区分实参。读取诊断的 `ErrorContext.parameters` 和 `ParameterNotice.parameters` 时也按这两种变体处理。硬件图的 `Design.parameters` 只含整数；用 `parameter_values()` 取得含布尔开关的完整集合。

## 验证结果

基线 `4a0af7b5`，公开工程和独立判据 `f9665325`、`aed3007a`，候选 `f3853e8d`。普通调试程序在[无 Python 的隔离环境](../experiments/stage158params/README.md#用候选复测)通过 1,024 组输入，以及两种会话、工程配置和错误恢复。矩阵三项逻辑运算数分别为 0、4、0。N=0 时只改 INVERT，输入 17 的输出从 17 变为 238，错误传入 1 不能替代 true；撤回后恢复 17 和全部原产物。

[限速器和图像滤波器的两种写法](../experiments/stage158params/public/README.md#两种参数表达是否改变硬件)各核对 12 档。每种写法每引擎 1,548 拍，双 RTL 和两级 RTLIL 在综合前后共 192 条回放。相比用“计数加一、开关编码为 1 或 2”的旧写法，同档同格式下的组合单元、路径级数和触发器位数不变。节省的是调用方与模块之间的编码约定，不是额外的电路优化。保留题和独立修改按[预登记协议](../experiments/through165/README.md)另计，见[零级旁路与校准配置](stage-158-hold.md#参数类型零级旁路不必写成一级)。
