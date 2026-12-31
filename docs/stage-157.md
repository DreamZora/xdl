# 用手里的 xumi 查询可运行的写法

同为四位，`a < b` 为什么报 `E_TYPE`？如果 `a` 是 `sint[4]`、`b` 是 `uint[4]`，先确定 `b` 表示什么。若它传输的是补码位型，用 `as_sint(b)` 按原位型解释；如果它真的是无符号数，不能直接套用这个改法。四位的 15 会被解释成 −1。

用开发版在新目录保存一份完整电路，直接检查这一组输入。只需一个 `xumi`：

```sh
xumi explain E_TYPE > less.xum
xumi less.xum --sim - <<'JSONL'
{"inputs":{"a":0,"b":15},"expect":{"lt":0}}
{"inputs":{"a":15,"b":0},"expect":{"lt":1}}
JSONL
```

末行应为 `checked: 2`。删去 `as_sint` 就会重现诊断。每份示例都带有注释形式的 JSONL 预期，使用默认参数时可把末尾各行去掉开头的 `// ` 后交给 `--sim -`。

## 按眼下的问题选例

运行 `xumi explain` 查看当前构建提供的主题。每次只查一个主题；名称区分大小写。查不到时，标准错误里也会列出可用主题和纠错提示。查到时，标准输出是能直接保存和编译的 Xumi。

索引末尾方括号内的词只用于查找。例如 `xumi explain concat` 和 `xumi explain cat` 返回同一份电路，拼接仍然写 `cat(高位, 低位)`。

| 命令 | 要点 |
| --- | --- |
| `xumi explain syntax` | 模块、端口、局部组合逻辑和输出；用 `+&` 保留进位。在 shell 中查运算符时要加引号：`xumi explain '+&'` |
| `xumi explain parameters` | 用 `pos` 指定位宽、`nat` 指定下标、`bool` 选择模式。`-P HIGH=false -P INDEX=2` 读第 2 位，`HIGH=0` 不是布尔值 |
| `xumi explain sync`、`xumi explain mux` | 信号选择用 `en ? d : saved`。寄存器先声明，随后可以交错写 `drive`、`let` 和 `next`；[局部值先定义后使用](stage-158-order.md)，同一沿仍同时更新 |
| `xumi explain if` | 参数条件写 `if MODE == 2`，不用 `generate` 前缀；带时钟的模块把静态绑定写进 `sync`，寄存器声明、更新和输出在分支外。运行时条件用 `?:`；两个无硬件类型的常量不能直接作硬件比较 |
| `xumi explain cat` | 拼接。高三位为 5、低两位为 2，输出为 22 |
| `xumi explain bit_at` | 整数的第 i 位写 `bit_at(word, i)`，不是 `word[i]`。查 `bit`、`bits`、`slice` 也能看到静态切片 |
| `xumi explain sar` | 补码算术右移与按位取反，也可查 `invert` 或 `repeat`。四位的 −3 右移一位得到 −2。取反用与字同型的全一掩码异或；`!` 只反转一位硬件信号，不用 `~` |
| `xumi explain ram` | 查 `storage`、`memory`、`read_old` 可看到同址读写的结果。同步复位清读口并阻止写入，[保留存储内容](storage.md#rust-存储与镜像) |
| `xumi explain array_collect` | 按静态坐标收齐同一类型的元素；把四位输入的两半互换 |
| `xumi explain unpack` | 查 `pack` 或 `struct` 也可。用 `unpack(Header, raw)` 解记录，用 `Pair(raw)` 构造数组；`pack(value)` 把两者还原为位串 |
| `xumi explain E_SYNTAX` | 在 `sync` 开头声明寄存器，避免在更新后才声明状态 |
| `xumi explain E_TYPE` | 区分位宽和有符号性。查 `sint` 或 `signed` 也能找到同一份四位补码比较电路 |
| `xumi explain E_NAME` | `low` 和 `high` 是保留字。例子改用 `lo`、`hi` 互换一个字节的两个半字节。也可以查 `reserved`、`keyword`、`keywords`、`low` 或 `high` |
| `xumi explain E_DIV` | 编译期整除与向上、向下取整；按字节计数不会产生硬件除法器 |

遇到 `E_NAME` 先看具体诊断。若报 `reserved word`，同时改声明和引用；改端口名时还要改调用方。直接运行 [`xumi explain E_NAME` 的示例](../src/commands/explain/swap_halves.xum)，输入 171（0xAB）得到 186（0xBA）。若报未知局部值，则先查拼写、作用域和声明位置，不要一律改名。

[记录与数组对照](../src/commands/explain/layout.xum)把四位的 13（二进制 1101）分成两个两位值。记录首字段在高位，值为 3；数组第 0 项在低位，值为 1。两种值打包后都等于 13。不能用 `unpack` 把数组当成记录。

[主题表](../src/commands/explain/mod.rs)随程序编译，不查外部目录。[移位与掩码](../src/commands/explain/shift_word.xum)需要 `word-ops`。静态分支需要 `static-generate`，按坐标收集及记录与数组对照另需 `named-data`。无效或未启用的主题返回 `E_REQUEST`；不能根据版本号推断可用主题。每次查询在内存里重新编译该例并用原生解释器核对默认输入与预期，任一环节失败都返回 `E_EXAMPLE` 和底层错误，不输出失效源码。自定义参数和工程仍要用自己的测试验证。

[复测方法、历史诊断和漏查词](../experiments/stage157/README.md) · [完整语法](syntax.md) · [为什么要验证示例](ai-edit-efficiency.md#首稿为什么失败)
