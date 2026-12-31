# 第 92 阶段　按推进沿对齐数据和有效位

**第 92 阶段保留 `std.queues.XDelay` 的原接口（[开发版现名 delay](../stdlib/std/delay.xum)），用一个实例描述整条同使能延迟线。** 帧标签需要停顿，排序网络每拍前进。两种工程都能用这个接口，综合成本与采用同一输出约定的手写实现相同。调用时应复用末端已有的空载置零逻辑。逐级串接和重复屏蔽都实测产生了额外组合单元。

## 候选与使用边界

[冻结候选](../experiments/stage92/candidate/std/XDelay.xdl) `9f303f4d` 来自 `601edc18` 的实验模块，增加 `@verified(W == 8, N == 2)`。下面是[帧标签调用](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/packed/FrameTags.xdl)中的关键连接，文件开头用 `import std.queues as Q`。

```xumi
let advance = !delay.valid_out | consume
inst delay = Q.XDelay[W = 5, N = N](clk = clk, rst = rst, advance = advance,
    valid_in = valid_in, data_in = payload)
```

- 高有效同步复位优先，在上升沿取消所有在途记录，输出有效位和数据均为零。首次复位前不能依赖已清零的输出。
- 非复位上升沿且 `advance=1` 才计一次推进。第 k 次推进采样的新输入，在第 k+N−1 次推进沿后可见。N=1 在采样沿后即输出。`valid_in=0` 也会占一个位置，空泡到达时数据输出全零。
- `advance=0` 冻结整条线。末级有效可以保持多拍，调用者按消费条件在沿前计交付。若末级有效且尚未消费，仍置 `advance=1` 会移走原记录。逐级独立反压、跨时钟、非零复位值或观察中间抽头的需求另行实现。
- W、N 均为正整数，N 可以大于 W。除声明点外的合法组合会给出可定位的 `N_UNVERIFIED_PARAMS` 提醒。此处的实测范围不改变源文件中的验证声明。

## 最小边界

[用例](../experiments/stage92/delay/__init__.py) `5a90c964` 按推进计数为每个有效输入登记到期时刻。[独立调用](../experiments/stage92/delay/DelayProbe.xum)覆盖 (W,N) 为 (1,1)、(1,2)、(1,3)、(8,2)、(3,5)、(65,2)。当 W=1，每次复位后用 N 次推进填入所有有效位和数据位组合，包含空泡中的两种底层数据。交叉每种复位、推进、有效和数据输入，再连续移入 N 个空泡排空。三档共 64 + 256 + 1,024 = **1,344 个状态与输入组合**。宽数据另测逐位移入、带载停顿、停顿期间复位和排空。

六档四种输出均得到 (W+1)×N 个触发器、W 个组合单元、一级组合深度。W=65、N=2 的状态达 132 位，显式事件解释和四种输出均能运行，强制 ORC 会报 `E_TARGET`，当前上限 128 位。这是引擎限制，未缩窄参数域，也未把拒绝计为执行通过。

## 正式库复测与 ORC 宽度边界

[新版实现](../experiments/stage92/delay/optimization/std/XDelay.xdl) `34b3450e` 先保留仍会进入下一级的位，再拼入新帧。N=1 直接取新帧。原实现先拼入再截断，临时值 `shifted` 比状态多一帧。两版都保持相同的寄存器、推进和输出语义。W=64、N=1 本来只需 65 位状态，却因 130 位临时值在强制 ORC 时被拒绝。现在所有中间节点都在实际状态宽度内。

[新增配对证据](../experiments/stage92/delay/optimization/results.json) `b62c8f49` 记录十组新旧实例。逐一从 IR 读取寄存器、临时信号和最大节点宽度，分别对照独立预期。每组新旧版本各跑九路并核对映射、状态、事件、提示和四种输出的综合结果。每组仍得到 (W+1)×N 个触发器、W 个组合单元、一级组合深度。

| W、N | 状态位 | 旧 → 新临时位宽 | 强制 ORC 的结果 |
| --- | ---: | --- | --- |
| 63、1 | 64 | 128 → 64 | 两版均通过 112 拍 |
| 64、1 和 65、1 | 65、66 | 130 → 65，132 → 66 | 由拒绝转为通过 113、114 拍 |
| 127、1 和 63、2 | 128 | 256 → 128，192 → 128 | 由拒绝转为通过 218、114 拍 |
| 31、4 和 15、8 | 128 | 160 → 128，144 → 128 | 由拒绝转为通过 66、50 拍 |
| 128、1 和 42、3 | 129 | 258 → 129，172 → 129 | 两版均在 129 位寄存器处拒绝 |
| 64、2 | 130 | 195 → 130 | 两版均在 130 位寄存器处拒绝 |

正式根及拟收录根各通过 32 例、47,098 个显式事件的九路核对。强制 ORC 通过 28 例、18,216 拍，另有 4 例在 129、130 或 132 位状态处正确拒绝。上表中的旧实现对照不重复计入。原 22 例的调用、成本、三条故障轨迹与四项预期诊断保持不变。归档用旧报告的完整摘要关联原始记录。真实状态超过 128 位仍需使用解释执行。

## 工程一　帧标签随下游消费推进

复用[独立帧号模型](../experiments/stage62flow/__init__.py)，每档 400 个上升沿、1,600 个事件，包含高电平期间翻转复位和输入、在下一上升沿前撤销的脉冲。按沿前握手计数，每档有一次阻塞时复位和四次帧号回绕。4 位帧号只在接受帧尾时递增。每份实现的 `where N <= 4` 来自现有手写对照的四个抽头。

| N | 接受 | 交付 | 复位取消 | 触发器 | 手写或单实例组合单元 | 逐级串接组合单元 |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 184 | 181 | 3 | 10 | 15 | 15 |
| 2 | 185 | 179 | 6 | 16 | 15 | 20 |
| 3 | 185 | 176 | 9 | 22 | 15 | 25 |
| 4 | 184 | 173 | 11 | 28 | 15 | 30 |

[手写](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/explicit/FrameTags.xdl)调用方 28 行，展开保留 28 位状态，综合会去掉未用级。[单实例](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/packed/FrameTags.xdl) 19 行，[逐级串接](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62flow/generated/FrameTags.xdl) 28 行，两者展开状态均为 4+6N 位。各路综合深度均为 4。串接多出的 5×(N−1) 个单元来自中间级也要对外保证空载数据为零，[第 62 阶段的单项对照](stage-62flow.md#组合单元为什么会增加)验证过该来源。

## 工程二　固定吞吐率排序网络对齐长度

[Sort8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/sortnet/Sort8.xdl) 的键、标签和比较交换网络保持原状。三个流水级的长度与有效位改由 W=4、N=3、恒推进的延迟线传递。[稳定排序模型](../experiments/sortnet/oracle.py)检查 650 拍的全部输出，覆盖长度 0～8 的 511 种二值排列，最长连续 514 拍输入。共接受 613 组、交付 611 组、复位取消 2 组，另有 35 个空泡。16 组有效输入长度为零，必须保留单独的有效位。

| 写法 | 调用方行数 | 子实例 | 双 RTL 组合单元 | 字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: | ---: | ---: |
| 原始逐路判断 | 121 | 32 | 1,609 | 1,611 | 1,124 |
| 仅换延迟线，保留原判断 | 114 | 33 | 1,613 | 1,615 | 1,128 |
| 手写寄存器，共用已置零长度 | 122 | 32 | 1,593 | 1,595 | 1,116 |
| 单个 XDelay，共用已置零长度 | 114 | 33 | 1,593 | 1,595 | 1,116 |

四种写法展开均为 303 位状态，综合保留 264 个触发器。双 RTL 和字级 RTLIL 的深度为 25，门级 RTLIL 为 15。仅换延迟线会多出 4 个单元。原调用方在出口再次判断有效位，每条通道也单独判断有效位。直接输出已置零的长度，并只用 `size3 > i` 判断第 i 路是否应显示，即可去掉冗余。手写共用掩码也得到相同结果，所以节省应归于调用方共享判断。

## 诊断、追溯与复测

[检查程序与归档](../experiments/stage92/delay/results.json) `0bdb6d0b` 覆盖上述 22 例。16 例含 XDelay 的调用方另用映射表核对来源文件摘要、状态声明、推进信号实参、实例和全部七个引脚在双 RTL 的位置。未传库根报 `E_IMPORT`，W=0、N=0 分别报 `E_PARAM`，用 8 位数据驱动推进脚报 `E_TYPE`，同时指向调用者和被调模块。

| 可通过类型检查的错误 | 解释执行的首次差异，均在沿后 |
| --- | --- |
| W=8、N=2，把推进接到输入有效位 | 第 4 拍 valid_out 应为 0，得到 1 |
| 帧标签 N=4，取消停顿 | 第 7 拍 tag 应为 16，得到 1 |
| 排序长度只延迟两级 | 第 3 拍 valid_out 应为 0，得到 1 |

每个错误先与独立模型比较，再核对 `--sim` 的 `E_MISMATCH` 与显式事件首差一致。四种输出综合前后还须逐位重现完整错误轨迹。正常用例合计 44,694 个事件，分别对照解释执行、双 RTL 和两级 RTLIL 综合前后九条路径，包含首次复位前的未知输出。另有 21 例共 17,429 个上升沿通过强制 ORC 的二态采样核对，首拍沿前返回空值。没有用这些二态输入推断任意未知控制位的等价性。

行数只计调用方非空、非整行注释的源码。通用成本来自 Yosys 0.52 的 `synth -flatten -noabc`，不计层次标记。Icarus 12.0 直接回放双 RTL，RTLIL 先经 Yosys 转写。未推断物理面积和频率。另见[独立保留任务](stage-92-hold.md)和独立修改评审。

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

从仓库根使用 Python 3.11+ 复测。外部工具需在 PATH 中，ORC 需 LLVM 21 共享库。默认核对冻结根，传 `--library-root "$old/stdlib"` 核对收录修订 `e7146ae8` 的正式根，或用 `--library-root experiments/stage92/delay/optimization` 单独复测新版。按 XDelay 源码摘要选择归档。普通版和 ORC 版的程序摘要可随构建变化，运行中须保持稳定。仅新版支持 `--write target/delay-pair.json`，先核对原 22 例，再将配对结果写入新文件。

```sh
python3 -m unittest discover -s experiments/stage92/delay -t .
cargo build --locked --release --bin xdl
CARGO_TARGET_DIR=target/stage92/finalorc cargo build --locked --release --features llvm-orc --bin xdl
python3 -m experiments.stage92.delay --compiler target/release/xdl --orc target/stage92/finalorc/release/xdl
old=$(mktemp -d)
git archive e7146ae8 stdlib | tar -x -C "$old"
python3 -m experiments.stage92.delay --compiler target/release/xdl --orc target/stage92/finalorc/release/xdl --library-root "$old/stdlib"
```
