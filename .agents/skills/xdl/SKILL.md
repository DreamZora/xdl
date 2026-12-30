---
name: xdl
description: 编写、修改、解释和调试 XDL 硬件描述语言的 .xdl 电路与 xdl.toml 工程。用于参数化硬件、时钟/复位、库例化、xdl 原生编译、仿真、RTL/网表输出及错误定位。Use for XDL HDL designs and the xdl CLI, not Xilinx Design Language or unrelated Verilog.
---

# XDL 电路与编译器

解释语法时直接回答；修改时先读相关短文件、调用点和测试，出现错值再追路径。弄清哪条边沿接受数据、停顿时保留什么、清空与使能谁优先、结果何时可见。只改一处实例时，别改共享模块的默认行为。

## 开始工作

用工程指定的可信 `xdl`，下文 `"$x"` 代表它的绝对路径。若在 XDL 编译器源码仓库，可用 `x="$PWD/target/release/xdl"`，需要构建时运行 `cargo build --locked --release --bin xdl`。在其他工程中优先用指定版本或 PATH 中的 `xdl`。若未安装且本技能来自可信 XDL 源码仓库，也可用该仓库已构建的程序。不要拿 Python 原型替代。

- 语法拿不准就查一项：`"$x" explain sync`、`"$x" explain ram`、`"$x" explain E_TYPE`。输出是经过编译和回放的完整源码。无参数的 `explain` 列出可用主题。旧发行版与开发版可能同号；没有该命令时以目标程序的 `--help`、已有电路和实际编译为准。
- 单文件用 `"$x" top.xdl --emit signature`；多文件重复 `--lib child.xdl`。有清单时先用 `"$x" project xdl.toml --inputs` 核对实际顶层、参数与库。不要把整个目录的 XDL 都塞进命令。
- 修复先复现，再用同一配置重放原反例与正常对照；新增功能按独立新预期验，重构还要看位宽、时钟、状态和延迟。回答时给关键命令和实际结论。

## 最容易误写的地方

| 意图 | XDL 写法 |
| --- | --- |
| 拼接、取位、切片 | `cat(upper, lower)`，不是 `concat`。整数第 i 位用 `bit_at(word, i)`，不是 `word[i]`。第 0 位最低，i 是编译期下标。`slice(word, hi, lo)` 两端都含，切一位仍是 `uint[1]`，不同于 `bit` |
| 生成与选择 | 参数比较用 `if MODE == 2 { let v = a } else { let v = b }`，不加 `generate`。硬件条件用 `let v = sel ? a : b`。静态块内生成绑定，在外层统一写 `next` 或 `drive` |
| 数值 | `pos` 正整数，`nat` 含 0，`bool` 传 `true/false`。常量 `/` 必须整除；取整用 `$floor_div`、`$ceil_div`。硬件加法 `+%` 回绕、`+&` 保留进位。没有隐式截断、扩宽或符号转换 |
| 状态 | 同步块先声明 `reg`。局部 `let` 先定义后用，可与方程交错。每个寄存器一条 `next`，每个输出一条 `drive`。同沿读旧值、同时提交。需保持时写 `next q = en ? d : q` |

## 先看一个完整模块

把数据最高位放到原字前面。默认 4 位输入 9（1001），输出 25（11001）；关掉标志后仍输出 5 位，值为 9。

```xdl
module tag_word[W: pos = 4, MARK: bool = true](in d: uint[W], out q: uint[W + 1]) {
    if MARK {
        let tag = bit_at(d, W - 1)
    } else {
        let tag: bit = 0
    }
    drive q = cat(tag, d)
}
```

## 可直接运行的例子

路径相对 `SKILL.md` 所在目录。只读最接近任务的一例；不要将示例复制进用户工程参与构建。

```sh
# 在技能目录执行。x 已指向编译器；短测改时钟参数，不改源码。
"$x" assets/blink/blink.xdl -P CLK_HZ=8 --sim assets/blink/eight_hz.jsonl
"$x" assets/blink/blink.xdl --emit sv
```

[分频灯](assets/blink/blink.xdl)默认 50 MHz → 2 Hz，每 12,500,000 拍翻转。短测复位后每两拍翻转，五次沿后读数为 0、0、1、1、0。第二条用默认参数生成 24 位计数器。

- **选写法**：[语法与电路](references/language.md) — [加法器](assets/adder/adder.xdl)、[并行选通](assets/lanes/lanes.xdl)、[掩码 RAM](assets/ram/masked_store.xdl)、[双钟报警](assets/crossing/alarm_bridge.xdl)。
- **构建与复用**：[编译、工程与库](references/compiler.md) — [双实例计数](assets/pair/counter_pair.xdl)、[用户库补码乘法](assets/signed/scale.xdl)、[标准库反压流水](assets/stream/pixel_pipe.xdl)。
- **验证与修复**：[激励、首差与审阅](references/debug.md) — 从[停采清空错误](assets/pair/fault/counter.xdl)定位到寄存器更新，再用接线和状态预算验收。

只在验收技能示例时整批运行 `sh scripts/check-examples.sh "$x" "$std"`，`std` 为与该构建配套的标准库根。带 ORC 的构建可在命令末尾追加 `orc`。普通修改只跑相关检查。
