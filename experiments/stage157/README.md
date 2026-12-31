# 从诊断查到可运行的电路

[第 156 阶段](../../docs/ai-edit-efficiency.md)的例子里，两个首稿都照用了常量函数的参数类型，接着又违反了声明顺序。保留三份短输入和与源码无关的引脚预期，核对示例能否消除同类问题。先从仓库根复现：

```sh
d=experiments/stage157
for n in flag order sign; do
    "$x" "$d/$n.xum" --sim "$d/$n.jsonl"
done
"$x" explain syntax
```

基线 `x` 为 `4a0af7b5` 的普通或静态 ORC 优化程序。两套程序各得到下列三条诊断，`explain syntax` 均报 `unexpected argument syntax`。以下位置和修法仅针对基线；后续版本如已支持原写法，应按相同引脚预期直接通过。

| 工程 | 基线首错 | 行为要求与可行修法 |
| --- | --- | --- |
| [flag](flag.xum) | 1:19 `E_SYNTAX`，模块要求 `pos` | 默认直通，第二档取反。头部改成 `FLAG: pos = 1`，调用改用 `changed(FLAG - 1)`，常量函数仍可接收零 |
| [order](order.xum) | 5:9 `E_SYNTAX`，`let` 太晚 | 上升沿存一位，复位清零。把 `let` 移至 `next` 前，两个非复位沿的沿前和沿后读数应不同 |
| [sign](sign.xum) | 2:18 `E_TYPE`，同宽但异号 | 按四位补码比较，两侧位型保持不变。把右侧改为 `as_sint(b)`，0 小于 −1 为假，−1 小于 0 为真 |

两套基线都用默认解释器核对了改稿：默认配置分别通过 2、3、3 拍。

## 复查当前程序

先试[电路作者入口](../../docs/stage-157.md)。开发机做回归时，从根目录运行：

```sh
cargo test --locked --bin xumi --test explain
cargo test --locked --no-default-features --target-dir target/none --test explain
python3 -B -m experiments.stage157 target/debug/xumi
python3 -B -m experiments.stage157 target/none/debug/xumi --minimal
```

复查历史结果时用对应程序和脚本：第 157 阶段程序 `590b34ba` 配 `9d7557ff` 的脚本，第 158 阶段程序 `047cd483` 配 `4779be98` 的脚本。第 165 阶段盲测用 `e5c589e8`，新查询入口另测。

隔离程序复测需 Linux x86-64、bubblewrap 和宿主 Python 3.11+。也可将第一条 Python 命令的程序路径换成解包的普通程序；静态 ORC 包另加 `--static-orc`。只读项目目录初始为空，宿主逐次存入查询结果与测试输入，隔离区仅挂载这份工作副本、当前程序和普通构建所需的基础系统运行库。无 Python、仓库、示例文件或网络依赖。所有构建都按命令默认值使用解释器。

## 原始记录

`047cd483` 使示例与第 158 阶段的语法一致。原来的 `flag` 和 `order` 原样通过，另核对 `FLAG=1` 时输出反转。把 `HIGH` 误传为整数 0、把 `INDEX` 误传为 false、令宽度为 0 均须报 `E_PARAM`；改用 `HIGH=false` 和 `INDEX=2` 后，输入 4、8 应分别读出 1、0。故意把寄存器移到 `next` 之后仍报 `E_SYNTAX`。同宽异号仍按原例修复。普通调试构建发布的 8 个主题、14 组预期和另测的 287 组输入通过，最小构建为 6 个主题、11 组预期和另测的 267 组输入。

候选 `590b34ba` 在普通调试构建中列出 8 个主题，发布的 14 组预期全部回放通过。另测 284 组：四位有符号比较全部 256 对、两位交换全部 16 种输入、4 项非默认参数以及三份原始诊断修复后的 8 拍。最小构建拒绝 `if` 和 `array_collect` 查询，其余 6 个主题共 11 组预期、265 组额外检查通过；不执行含静态分支的修复。两套构建都拒绝未知主题后恢复正确查询。

[命令测试](../../tests/explain.rs)把三条诊断的改法反向应用，核对错误码与源区间。单元测试另将嵌入示例改成未定义引用或错误的输出预期，两者均被拒绝。

## 第 165 阶段暴露的查询缺口

用 `e5c589e8` 的程序在仓库根重放。盲测时查询过的下列 14 个词均报 `E_REQUEST`，标准输出为空：

```sh
for topic in concat bits ram where bit storage signed arithmetic array read_old memory arrays generate slice; do
    "$x" explain "$topic"
done
for n in concat bit mode; do
    "$x" "experiments/stage157/missed/$n.xum"
done
```

三个最小反例均在该版本的普通构建被拒绝。后续只扩充查阅入口：不能为了让示例跑通而新增语言别名或改变位宽推导。

| 原始错误 | 首条诊断 | 要验证的修正 |
| --- | --- | --- |
| [拼接](missed/concat.xum) | 2:15 `E_CALL` | 三位高字与两位低字合成五位，结果为高字 × 4 加低字 |
| [整数字取位](missed/bit.xum) | 2:19 `E_NAME` | 第 3 位为 1 的字返回真，不能把整数位当成数组元素 |
| [参数比较](missed/mode.xum) | 2:21 `E_TYPE` | 两档配置分别直通和取反，配置不引入运行时选择器 |

`638fa9d6` 的普通调试构建现能用这 14 个词找到正确的示例，未知词返回本构建的索引，三个错误电路仍按原位置拒绝。隔离复验覆盖 11 个主题，21 组随程序提供的预期和 586 组独立输入。相对 158 的 287 组，新增 32 组拼接、256 组取位与切片、8 拍 RAM 和 3 组静态选择。两档 `MODE` 的 IR 分别只有引用和引用加取反，没有硬件比较器或选择器。

最小构建通过 9 个主题、18 组示例预期和 563 组独立输入，不提供 `if`、`array_collect` 或指向它们的检索词。整数下标写法在这个构建中直接报 `E_SYNTAX`。新检查重放历史查询，不把结果计为新的 AI 作答。

后续补验的 `unpack` 查询在 `638fa9d6` 仍未命中，复查该程序用 `8a62f94a` 的脚本。`861644a4` 增加[记录与数组对照](../../src/commands/explain/layout.xum)。在普通调试程序中用 `pack` 和 `unpack` 取得同一份电路，遍历全部 16 个四位输入，同时检查高位首字段、低位首元素和两路重新打包结果，数组误传给 `unpack` 报 `E_TYPE`。隔离复验合计 12 个主题、22 组示例预期和 602 组独立输入。最小构建不列出也不接受这两个查询，仍通过 9 个主题、18 组示例预期和 563 组独立输入。

## 技能试验中的补码和保留字查询

`9c9e57ec` 能查 `signed`，但查 `sint` 或 `E_NAME` 时返回 `E_REQUEST`。在仓库根用开发程序重放[原始误用](missed/reserved.xum)，首条命令预期退出 1：

```sh
"$x" experiments/stage157/missed/reserved.xum
out=$(mktemp -d)
"$x" explain E_NAME > "$out/swap_halves.xum"
echo '{"inputs":{"word":171},"expect":{"q":186}}' | "$x" "$out/swap_halves.xum" --sim -
"$x" explain sint
```

`fb4862a4` 登记反例。`ba87d94e` 在原位置（第 2 行第 9 列）保留 `E_NAME` 和改名建议，同时指向可运行示例；只改 `low` 后会在第 3 行第 9 列拒绝 `high`。两个名称均替换后能编译。换名建议仍避开已有名称，修改端口时仍提示核对调用方。

按[隔离命令](#复查当前程序)核对所有检索词的实际输出、错误恢复及 256 个输入的半字节交换。普通调试构建通过 13 个主题、23 组自带预期与 858 组独立输入；最小构建通过 10 个主题、19 组自带预期与 819 组独立输入。复查第 165 阶段的 12 主题结果时，使用当时的 `9c9e57ec` 程序与 `749f34d6` 脚本。

## 查运算符、结构体和字移位

三组作答时的版本 `744c6381` 未识别 `struct`、`+&` 和 `sar`。按 `9b7b62af` 的脚本复查旧查询集。改进版用以下命令，注意把 shell 中的 `+&` 括在引号内：

```sh
"$x" explain '+&'
"$x" explain struct
out=$(mktemp -d)
"$x" explain sar > "$out/shift_word.xum"
echo '{"inputs":{"d":13,"flip":1},"expect":{"half":14,"bits_out":2}}' | "$x" "$out/shift_word.xum" --sim -
```

`db0b220f` 记录误用，`4a1ca2fa` 让前两条查询复用加法和布局示例。第三条返回[移位与掩码电路](../../src/commands/explain/shift_word.xum)。同宽字取反不能写 `~word` 或 `!word`，分别在原位置报 `E_SYNTAX` 和 `E_TYPE`。改成 `word ^ mask`，例如四位无符号字异或 15；对一位信号仍可用 `!`。静态分支和 `sync` 并排时，诊断提示把绑定放入同步块中。

[隔离复测](#复查当前程序)在默认调试构建中通过 14 个主题、25 组示例预期和 910 组独立输入。比上次多 16 组固定掩码、32 组补码移位与动态掩码、4 组同步块内静态选择。最小构建只增加固定掩码 16 组，合计 10 个主题、19 组预期、835 组独立输入；拒绝缺少字运算的查询，也不提示调用不可用的 `explain invert`。
