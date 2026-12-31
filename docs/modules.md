# 第二阶段验收记录 · 模块、特化与增量编译

Rust 版支持[本地源码库](source-libraries.md)。在库内按成员名引用，在调用文件中用 `import` 和限定名，不同库可以有同名模块。实例可按名传入[多个载荷类型](stage-131-types.md)，例如 `M[A = Frame, B = sint[W]]`。每个类型形参都必须显式绑定，`-P` 可覆盖顶层的[整数和布尔参数](stage-158-params.md)，不用于绑定载荷类型。

本文记录第二阶段 Python 原型。Rust 编译器的操作与实测见 [7a](stage-7a.md)、[N1b.1 同钟父子异步复位](stage-n1b1.md) 与 [8c 多时钟层次](stage-8c-rust.md)。Rust 允许[实例输出前向引用](syntax.md#rust-跨实例接线)，按组合路径查环。[独立语句可交错](stage-158-order.md)，下文的声明顺序限制保留为 Python 原型规则。

**已完成。** 一个实例保留自己的名字、连接和状态。相同模块的相同实际参数只展开一份定义。编译器可在同一进程中复用词法结果、检查过的定义和已生成的 RTL。状态隔离通过真实层次 RTL 验证，编译缓存中不存放仿真状态。

后续[存储与跨域验收](storage.md#硬件图与实测)加入了接口不变但 RAM 同址冲突策略改变的调用者失效测试，以及异步队列修改深度后的错误恢复。多域通道可在具名域模块中声明，Python 原型的 `inst` 仍不能绑定多域子模块。

## 从三层计数器开始

从仓库根执行。每个文件声明一个模块，第一份是顶层，其余文件逐个用 `--lib` 列出。定义按模块声明名索引，文件名可不同。交换库文件顺序不会改变绑定。

```sh
python3 -m experiments.syntax examples/hierarchy/Pair.xum \
  --lib examples/hierarchy/Lane.xum --lib examples/counter/next.xum
```

命令默认输出完整 SystemVerilog。加 `-o pair.sv` 保存，加 `--emit signature` 查看顶层特化接口，加 `--emit ir` 查看完整项目硬件图。只读单文件时保留[第一阶段](ir.md)的输出格式。

[Pair](../examples/hierarchy/Pair.xum) 通过 [Lane](../examples/hierarchy/Lane.xum) 复用原有 [Counter](../examples/counter/next.xum)。顶层默认 `W=8`，两个实例的使能相互独立。

```text
Pair
├── narrow    Lane$W$8
│   └── counter    Counter$W$8
└── wide      Lane$W$16
    └── counter    Counter$W$16
```

下方是 Lane 的完整源码。右边的 `W` 在调用者中求值，左边的 `W` 是被调用模块的参数名。右值只求一次，再交给下一层。顶层取 8 时，宽通道先算出 16，再逐层传递 16。

```text
module Lane[W: pos = 4](
    in clk: clock, in rst: reset, in run: bit, out data: uint[W]
) where W <= 64 {
    sync rising(clk) reset high(rst) {
        inst counter = Counter[W = W](clk = clk, rst = rst, enable = run, clear = 0)
        drive data = counter.value
    }
}
```

在编译命令后加 `-P W=33` 可复现约束失败。窄通道合法，宽通道要求 66 位。诊断包含 `Pair.wide`、Lane 中的 `W <= 64`、求值后的 `66 <= 64` 和 Pair 中的调用位置。修复为 `W=32` 后，64 位宽通道可通过。失败时命令行返回非零，不输出半份 RTL。

## 语言和硬件边界

开发版允许在公开 `pos`、`nat`、`bool` 参数和类型形参后写[不可覆盖的派生常量](compile-time.md)。例如 `[D: pos = 16, const AW = $uint_bits(D - 1)]` 的实参只有 D。传入 AW 会报 `E_PARAM`，即使传入值恰好正确。模块特化、签名参数、覆盖声明只以公开输入为准；修改派生表达式或所用函数的源码仍使相应定义及其上层失效。

| 语法 | 本阶段规则 |
| --- | --- |
| `where W <= 64` | 端口列表后可连续写多条，逐条检查。每条比较两个展开期自然数，支持 `== != < <= > >=`，可用参数、[编译期算术](syntax.md#编译期运算)、派生常量、`const fn` 和 `$uint_bits`、`$packed_width`、`$floor_div`、`$ceil_div`。不接受运行期信号。失败报 `E_CONSTRAINT` |
| `inst u = M[W = W + 1](a = x)` | 实例和 `let` 可交错，放在寄存器声明及同步器之后、更新和输出之前。参数可省略并使用默认值。每个输入按名字绑定一次，输出不能作为输入端口写入 |
| `u.y` | 只读已经声明的实例输出。可作下一实例的输入或参与表达式。输出名称和位宽按子模块签名检查，`bit` 和 `uint[1]` 保持不同类型 |
| `clk = clk, rst = rst` | 时序实例放入所属 `sync` 块。按名字直接绑定该域的时钟和复位，采样沿、复位有无、方式和极性必须相符。控制端口不可用组合表达式替代 |
| `inst` 与 `where` | 两者成为保留字。顶层 `-P` 只覆盖顶层参数，不会按名字直接修改子模块 |

组合子模块可用于组合或时序上下文。时序父模块可有多个域，子模块输出继承调用域，不能通过实例把异域数据伪装成本域数据。此处的 Python 原型支持组合或单域子模块，后者允许同步复位或无复位。Rust 另支持[同钟直接异步复位](clocking.md#单钟层次复位)和[跨层共享的同步释放](clocking.md#多时钟层次与同步释放)。多域实例按各端口的域分别映射。锁存器、同一状态双沿更新及 `@async` 输入仍不作为子模块接口。

当前要求每个输入都有绑定，允许输出未使用。禁止引用尚未声明的实例，也禁止递归实例化同名模块。未知模块和重名报 `E_MODULE`，递归报 `E_CYCLE`，缺少或误写输入端口报 `E_PORT`。库清单中的文件均会检查模块声明和重名，只有顶层可达的特化才检查完整主体。

## 签名、实例与图

[签名](../experiments/syntax/design.py)包含规范化实参、约束、端口方向和类型、域、复位、锁存控制与来源位置。签名描述实际特化，当前没有单独导入签名文件的链接器。顶层保留原模块名，子定义用模块名加声明顺序中的参数名和值命名。`$` 不能出现在 Xumi 源标识符中。默认实参和显式传入同值共享定义。

[项目 IR](../experiments/syntax/project.py) 使用 `xumi-project-v1`。从 `top` 进入 `definitions`，沿 `instances.<实例名>.definition` 找到下一层。每个实例保留调用处 `at`、所在域、控制接线、数据输入节点编号和输出信号名。节点编号属于当前定义。跨层查找寄存器时需要保留完整实例路径，例如 `Pair.wide.counter.count`。只以定义名和寄存器名索引状态会把相同特化的实例合并。

[绑定器](../experiments/syntax/instances.py)在调用点检查输入。[图校验器](../experiments/syntax/verify_ir.py)按声明顺序复核输入表达式、控制绑定和输出域。子模块依赖按显式栈展开。定义按依赖顺序输出，子模块先于调用者。独立的二态测试求值器仍用于第一阶段单模块语料。多模块行为由 Icarus 仿真和 Yosys 层次检查覆盖。

## 连续编辑时怎么使用

单次运行命令会启动一个新进程。要跨编辑复用定义，可保持[增量会话](../experiments/syntax/session.py)运行。每收到一行 JSON 就重新读取文件，返回一行结果。下例先编译两次相同设计，再把顶层宽度从 8 改为 16。

```sh
printf '%s\n' '{}' '{}' '{"params":{"W":16}}' | \
  python3 -m experiments.syntax.session examples/hierarchy/Pair.xum \
  --lib examples/hierarchy/Lane.xum --lib examples/counter/next.xum
```

| 请求 | 重建 | 复用 |
| --- | --- | --- |
| 第一次 | Pair 及两组 Lane、Counter | 无 |
| 文件未改 | 无 | 全部 5 份 |
| 改为 `W=16` | Pair、32 位 Lane 和 Counter | 原宽通道的 16 位 Lane 和 Counter 现在用于窄通道 |

每次请求提供完整的 `params` 覆盖集，省略则回到源码默认值。`emit` 默认值 `check` 只展开和检查，另支持 `rtl`、`sv`、`v`、`rtlil`、`gates`、`signature` 和 `ir`。导出结果位于同名字段，例如 `{"emit":"v"}` 返回的 `v` 字段包含 Verilog-2001。Python 接口用 `build.rtl(target="v")` 选择同一目标。成功时查看 `rebuilt` 和 `reused`。失败时返回 `ok=false` 和 `error`，会话继续接收修复请求。有过失败的会话在输入结束时返回非零。单次结果看对应行的 `ok`。

也可从 Python 直接提供一份完整源文件快照。每次调用必须包含所有依赖，省掉一个文件等于删除它。

```python
from pathlib import Path
from experiments.syntax.project import Project

paths = ["examples/hierarchy/Pair.xum", "examples/hierarchy/Lane.xum",
         "examples/counter/next.xum"]
sources = {path: Path(path).read_text() for path in paths}
project = Project()
first = project.build(sources, "Pair")
second = project.build(sources, "Pair", {"W": 16})
assert set(second.reused) == {"Lane$W$16", "Counter$W$16"}
assert second.rtl() == Project().build(sources, "Pair", {"W": 16}).rtl()
```

### 失效与恢复

1. 以路径和完整文本识别源文件。未变的文件复用词法结果。文件移动、注释或位置变化也会失效，保证诊断和源码映射不陈旧。
2. 按模块和声明顺序的实际参数复用已检查定义。相同参数的多处调用保留各自端口绑定。每次构建中首次成功展开才加入可复用集合。
3. 源文件改变时，其所有特化及传递调用者失效。即使外部端口不变，也会重查依赖它的调用者。未受影响的兄弟定义仍可复用。输出缓存另区分符号名、仿真模式、[源码注释开关](rtl-readability.md)与[目标格式](compiler-evaluation.md#第四阶段输出规划)。`rtl` 与 `sv` 共用缓存。由 `sv` 切换到 `v` 时复用已检查的定义，分别生成各格式文本。
4. 检查成功后发布新快照，只保留当前可达定义。检查失败时不替换上一次成功结果，下一次仍使用当前输入来验证依赖。IR 重新导出，运行状态不在编译缓存里。没有跨进程磁盘缓存。

## 验收与测量

```sh
python3 -m unittest discover -s experiments/syntax -t .
python3 -m experiments.syntax.check_instances
python3 -m experiments.syntax.measure_project
```

- [64 路计数器](../experiments/syntax/check_instances.py)交错使用 8 位、16 位两种特化。Yosys 确认两份子定义各实例化 32 次。Icarus 检查仅使能第 17 路、逐路使能、交错推进、禁能、同步复位和两种位宽回绕。三层 Pair 另跑四份依次编辑的硬件，逐份综合，共核对 2,120 个仿真样本。
- [增量反例](../experiments/syntax/test_incremental.py)对照热构建与干净构建的 RTL、IR 和异常文本。覆盖同名参数三层转发、只改实现、修改接口、删除、移动、重命名、成环、约束及类型错误后恢复。256 层调用链检查从空缓存开始和预热后半段再编译的结果一致。
- [连接负例](../experiments/syntax/test_instances.py)检查端口漏接和重复绑定、错误极性和边沿、误用外域输出、改动单个实例实参及跨行引用。原有 115 份 RTL 与第一阶段基线逐字节一致，72 项等价检查通过。

[测量脚本](../experiments/syntax/measure_project.py)以同一份三层 Pair 为输入，在同一进程配对执行 101 轮，每轮随机决定两版顺序，种子 42。每次编辑前恢复同一成功快照。每轮在计时外核对 RTL 和 IR，表内为从内存源快照到输出 RTL 的中位时间。环境为 Linux x86-64、Ryzen 9 7945HX、Python 3.14.4，使用 `taskset -c 2`。外部工具为 Icarus 12.0、Yosys 0.52。

| 编辑 | 新建 Project | 复用 Project | 重建定义数 |
| --- | ---: | ---: | ---: |
| 内容未改 | 705.8 µs | 27.2 µs | 0/5 |
| 翻转顶层一个使能 | 800.4 µs | 292.6 µs | 1/5 |
| 顶层宽度由 8 改为 16 | 804.6 µs | 382.5 µs | 3/5 |
| 共享叶计数器每次加 2 | 688.6 µs | 605.6 µs | 5/5 |

不计进程启动、读取文件、JSON 序列化、仿真或综合。这组结果仅反映该小项目的编辑范围。共享叶模块变化时所有调用者都要重建，收益明显小于只改顶层的情况。
