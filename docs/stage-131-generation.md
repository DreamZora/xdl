# 生成普通 Xumi，按行找回模板坐标

重复的实例和边界分支写成 `.xum.in`，不等长布局、重排和运行期选择写成 TOML。
两种输入都由同一个 `xumi` 直接生成普通 Xumi 和同名 `.xum.json`。例如，改动一条
图像邻接规则后，可以先检查生成的电路，再从报错行回到原坐标：

```sh
x=target/release/xumi
"$x" expand experiments/stage47a/Morph.xum.in -o target/generated/Morph.xum --compile
"$x" topology target/generated/Morph.xum 12
"$x" expand experiments/stage47a/Morph.xum.in -o target/generated/Morph.xum --compile --check
```

第 12 行来自 [Morph.xum.in 第 17 行](../experiments/stage47a/Morph.xum.in#L17)，
坐标为 `r=0, c=1`，取本点与左邻。文件行号从 1 开始，轴坐标从 0 开始。
`--check` 以当前参数重新生成，在内存中比对两份文件的全部字节，不写盘。
改用 `-P ROWS=3 -P COLS=4 -P DILATE=1` 后，先去掉 `--check` 发布新结果。

## 何时检查调用

- 只指定输入和 `-o FILE.xum` 可以生成片段。加 `--compile` 时，用本进程的编译器在替换前检查顶层、库和实例，替代旧展开命令的 `--compiler PATH`。传入 `--lib FILE`、`--library KEY=FILE` 或 `--library-root DIR` 也会开启检查。它们可重复传入；相对导入以生成文件所在目录为准。
- 两个命令的 `--root DIR` 默认为当前目录。模板必须位于根内，侧表保存相对路径。查行时使用相同的根。输出可以在根外。
- 已存在的输出须成对、属于同一个模板，且 Xumi 仍与侧表记录的摘要一致。拒绝符号链接、手改源码、缺半份或不同来源的结果。模板、编译或预算错误不会覆盖旧结果。两份文件分别替换，不支持并发写；中断后用 `--check` 核验。
- 查行会核对生成文件与模板摘要。对原生生成物和旧的 `expand` v1 侧表，还会按记录的参数重新生成并核对坐标。旧的 `Source.emit` 侧表只核对摘要和唯一匹配的行区间，不运行原生成程序。若要检查侧表内的参数是否仍是当前工程需要的值，传入这些值并用 `--check`。

例如检查[反相器链](../experiments/stage47a/Ring.xum.in)，再将末级回接首级：

```sh
ring() {
    "$x" expand experiments/stage47a/Ring.xum.in -o target/generated/Ring.xum \
        --lib experiments/stage47a/Invert.xum "$@"
}
ring
ring -P CLOSE=1    # 预期失败：E_COMB_LOOP
ring --check       # 开链产物仍然可用
```

环路诊断保留生成文件与库的行列，同时列出模板第 12 行的 `i=2,1` 和第 9 行的 `i=0`。
[延迟线模板](../experiments/stage47a/Deskew.xum.in)使用旧示例库，传入
`--library-root experiments/stdlib`，不要混用当前正式标准库。

## 从一张表生成硬件和软件常量

同一张 TOML 表既能给硬件模板提供参数，也能生成 C 头文件。下面的模板把两个偏移量写入头文件；`##` 在行首输出一个 `#`。删除某个元素、遗漏一列或填入非对齐值，命令会在写文件前拒绝，并标出模板行和循环坐标。

```sh
out=$(mktemp -d)
printf 'N=2\nBASE=[0x20, 0x80]\n' > "$out/ports.toml"
cat > "$out/ports.in" <<'END'
#param N
#param BASE[N]
#for i in N
#require BASE[i] % 32 == 0
##define PORT_${i} ${BASE[i]}u
#end
END
"$x" expand "$out/ports.in" --root "$out" --config "$out/ports.toml" -o "$out/ports.h"
"$x" topology "$out/ports.h" 2 --root "$out"
```

- `#param N` 需要提供标量，带默认值的旧写法保持可用。`-P NAME=NUMBER` 优先于配置中的标量。每个模板都必须声明使用的参数，表中多余的键会报错。
- `#param BASE[N]` 声明必填的无符号整数列，长度由已经声明的参数或常数确定，范围 1～4096。元素可直接传入完整 32 位值，静态算术结果、标量和模板内字面量仍为 0～2³¹−1。列下标从零开始。余数操作 `%` 和乘法优先级相同，除数不得为零。`#require` 与 `#if` 使用同一类比较；只检查实际展开的坐标。
- `.h` 不能用 `--compile` 或库选项，需由接收端的 C 工具链验证。侧表记录实际参数值；`topology` 复原生成时的坐标，核对当前配置须把同一份 `--config` 传给 `expand --check`。完整用法见[双主互连](../experiments/stage166/README.md)。

## 模板：循环、边界和限额

沿用[受限模板](stage-47a.md#模板约定)的输入和坐标格式，原生解析器只解释静态整数表达式。

- 在正文之前用 `#param NAME = 3` 声明十进制默认值，`-P NAME=5` 只覆盖模板参数。拒绝未知参数、重复覆盖和遮蔽。模板参数与循环轴用至多 63 个字符的 ASCII 标识符，沿用旧模板的保留字。
- `#for i in N` 从 0 到 N−1。内层维度可引用外层坐标。`#if` 支持一次 `== != < <= > >=` 比较，可有 `#else`，每个块用 `#end` 收束。所有分支都检查模板名称和表达式，只有选中的分支求值并输出。未生成的硬件需另选参数编译。
- `${i[-1]}`、`${i[+1]}` 会检查邻居是否越界；`${i+1}` 仅做算术。支持括号和整数加、减、乘、取余，算术结果在 0 至 2³¹−1。信号不可控制展开，不能执行调用或读环境变量。`//` 后原样保留。
- 输入 UTF-8、LF 或 CRLF，输出 LF。输入最多 1 MiB、16,384 行、每行 4,096 个字符。最多 64 个参数、8 个轴、16 层块、每轴 1 至 4,096 项、表达式 256 个字符和 32 层运算。执行语句加循环迭代最多 65,536 次，输出最多 4 MiB。循环或输出超限报 `E_QUOTA`。

## 拓扑表：分清静态切片和运行期选择

```sh
"$x" topology generate experiments/stage131generation/window.toml -o target/generated/window.xum --compile
"$x" topology target/generated/window.xum 8
"$x" target/generated/window.xum --emit sv
```

[完整表](../experiments/stage131generation/window.toml)将输入的第 1 至 20 位看作两行、每格 4 位，行长分别为 3 和 2。按列重排时从低位到高位依次取 `(0,0) (1,0) (0,1) (1,1) (0,2)`。静态重排只生成切片与拼接；按 `col` 读第 0 行则生成比较和选择链。第 8 行属于模板第 21 行的 `read[0]` 块。

| 对应的原工具操作 | TOML 写法 |
| --- | --- |
| `Layout` | `[layout.window]` 给出 `signal` 和正整数数组 `lengths`。默认 `width=1`、`offset=0`、`first="lsb"`。`msb` 反转元素次序，保留元素内部位序。 |
| `Source.emit` | 每个 `[[emit]]` 设 `role`、可选 `coordinate` 数组及 `text`。角色和坐标的组合须唯一。每个 `${key}` 引用块内的 `expr.key`，整个块对应一段生成行。 |
| 静态查询 | `expr.key = {op="at", layout="window", row=1, column=0}` 得到 `slice(pixels, 16, 13)`。同一坐标用 `lsb` 得到 13；`columns` 只需行号，`bits` 只需布局名。 |
| `pack` | `op="pack"` 以平衡的 `cat` 树拼接 `items`，首项在低位。可给出 Xumi 表达式数组、`{layout="window", row=0}` 或 `{layout="window", coordinates=[[0,0],[1,0]]}`。 |
| `RuntimeIndex` | `[index.column]` 声明简单信号名 `signal` 和无符号位宽 `bits`。`op="valid"` 取 `index="column"` 与 `count`（正整数或布局行）；`op="select"` 取同一索引与 `items`，可指定续行空格数 `indent`。 |

例中两位索引只能选三格，必须指定 `default="0"`。编码 3 时 `selected=0`、`valid=0`。
回退值不阻止写入；工程须在写许可路径上使用合法性条件。索引位宽是表中声明的前提，不从硬件端口推断。
拓扑表采用相同输入和输出字节上限，最多 65,536 行输出、每组最多 65,536 项，布局使用 32 位无符号位位置。

## 验收证据

[隔离复测](../experiments/stage131generation/README.md)仅在宿主机使用旧工具和独立模型。隔离后的程序从模板或 TOML 开始，直接生成、核验、检查调用并回放。

- 图像和延迟线各三档，生成源码及 v1 侧表均与旧版逐字节一致。解释器逐拍核对独立预期，图像 76、4,684、5 拍，延迟线各 384 拍，共 5,917 拍。
- 上述环路命中全部三处调用。另查缺输入、单轴 4,097 项、非法邻居、参数和坐标过期。恢复后开链的两个输入均符合预期。
- 不等长窗口对 21 个输入位分别置一，遍历 4 个索引码，共 84 组。按独立排列检查转置、选中值、空隙位和回退。去掉回退报 `E_DEFAULT`，改为取 `(1,2)` 报 `E_INDEX`，恢复后原产物通过 `--check`。
