# 类型参数与位串构造的隔离试验

[开发版类型参数](stage-115.md)由例化时显式传入，区别于本文的本地模板绑定；类型默认参数和返回类型的函数仍是试验。

**需要根据记录或枚举的布局调整位宽时，直接写 `uint[$packed_width(Pair) + K]`。** 多处采用同一规则时可把宽度交给[普通编译期函数](../experiments/compile_time/types/derived/frame_pair.xum)。两种写法都能由开发版 `xumi` 独立编译。保留 `T: type` 与返回类型的函数为显式试验：两类工程都能用普通 Xumi 完成，实验的额外收益只在不同布局确实共用一个选择策略时出现，还要维护一份允许的布局集合。

## 用户传入什么，编译器检查什么

[预登记](../experiments/compile_time/types/README.md) `b7b1b108` 固定选择和打包规则。纯组合叶模块根据 `take_b` 选择一对对象和附带字，输出原类型的 `chosen` 及位串 `frame`。对象占高位，附带字占最低 K 位。无时钟、复位、存储或额外周期。五种接法如下：

| 接法 | 要维护的内容 |
| --- | --- |
| 直接选择 | [排序](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/sortnet/Exchange.xdl)和[轮询](../experiments/compile_time/types/flow/inline.xum)各自选择数据，无额外模块 |
| 显式叶 | [两份独立模块](../experiments/compile_time/types/plain/)用 `uint[8 + K]` 和 `uint[2 + K]`，需要手工跟踪对象宽度 |
| 布局查询 | 在显式叶中把 8 或 2 换成 `$packed_width(Pair)` 或 `$packed_width(Mark)` |
| 数值派生 | [两份实现](../experiments/compile_time/types/derived/)的签名中 `const SIZE = widened($packed_width(Pair), K)`，`widened` 接受正整数，结果用作 `uint[SIZE]`。外部传 SIZE 在 1:37 报 `E_PARAM` |
| 类型实验 | [一份模板](../experiments/compile_time/types/frame.xum.in)的 `T: type = Pair` 在生成前绑定。声明的 `widened(payload: type, extra: pos) -> type` 只构造上述无符号向量。展开后仍由 Xumi 计算布局与位宽 |

[生成器](../experiments/compile_time/types/specialize.py)复用现有的有界模板和词法切分。只接受一个头部类型参数、一项固定形式的类型构造、1～16 个独立的单行记录或枚举声明。按名称绑定本地类型，选择时不接收调用方的声明、文件或表达式，也不向其他模块开放这些名字。类型实参在工具运行时给出，`K` 仍是普通 Xumi 实参。生成文件和模块名一一对应。原始模板交给开发版 `xumi` 在 1:17 拒绝 `type`；生成源码交给旧版 `5b30046c` 在 4:39 拒绝 `$packed_width`。

模板 13 行，手写两份叶共 20 行；类型绑定只减少需要分别修改的选择逻辑。新增一种不在集合内的类型仍须修改模板并复核调用者。每个生成文件保留原行号，但列和源映射属于生成后的 Xumi，不能把原模板直接交给编辑器跳转。两个调用方需要独立演进时，优先分开写，避免因共用模板把不相干的协议变更绑在一起。

## 两类电路的实际代价

[八路稳定排序](../experiments/compile_time/types/Exchange.xum)把原 12 位字拆成高 5 位的补位标志和键、3 位的初始位置、低 4 位的标签。比较器只比较前两项，保留标签随记录移动。24 个比较器各接两份叶实例。子实例从 32 增至 80，特化定义从 3 增至 4，48 个同型选择实例共享同一份无状态定义。[排序参考](../experiments/sortnet/oracle.py)按键稳定排序，覆盖长度 0～8、相等键和非满包。650 拍中接受 613 组，交付 611 组，复位取消 2 组。

[双源接收槽](../experiments/compile_time/types/flow/README.md)改用枚举保留操作及未分配编码。K 为 4 和 17 时各 260 拍，两档分别核对沿前和沿后共 519 次。每档接受 123 笔、交付 112 笔、复位取消 11 笔。满槽同拍替换 103 次。只改附带字宽不改变操作编码。

[逐项结果](../experiments/compile_time/types/results.json)按同一顶层输出，列出 Yosys `synth -flatten -noabc` 后的组合单元 / 最长级数 / 触发器位数。五种接法逐格相等。四种接叶版本连关闭来源注释后的四路导出文本也逐字节相同。内联版的结构与实例路径不同。旧编译器另验内联和显式叶，轨迹、签名及去来源四格式输出与开发版一致。

| 工程 | Verilog / SystemVerilog 各自 | 字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: |
| 稳定排序 | 1609 / 25 / 264 | 1611 / 25 / 264 | 1124 / 15 / 264 |
| 双源，4 位附带字 | 24 / 6 / 9 | 24 / 6 / 9 | 27 / 8 / 9 |
| 双源，17 位附带字 | 50 / 6 / 22 | 50 / 6 / 22 | 53 / 8 / 22 |

另用 [mixed](../experiments/compile_time/types/mixed.xum) 在同一个工程并列一个两位记录与两份两位枚举实例，枚举共享一个定义，记录保持独立。512 组穷举输入的四路均为 7 个组合单元、1 级、无触发器。各项均按冷建、常驻复用、四格式综合前后检查；首次复位沿前不采样。没有据此推断未知位传播或器件时序。

## 类型能拦住哪类错误

- 把 Pair 的高字段从 5 位增至 6 位，显式叶仍要求 12 位，9:19 报 `E_TYPE`，实际为 13 位。查询、数值派生和实验三种叶都自动增宽，逐一接收两侧各 512 个码字，各版 1,024 组解释结果相符，四路导出逐字节相同。这是单独的叶试验，原排序引脚仍为 12 位。
- [十项故障与撤回](../experiments/compile_time/types/edits.py)中，单改排序叶的字段顺序在 `Exchange.xum:8:50` 拒绝，连接到 `Sort8.cmp1_0.smaller`。另四项静态拒绝覆盖枚举改名、枚举换序、同宽记录换序和两位枚举误接两位记录。若两边都换序，类型检查重新通过，但排序原先的位段协议没有一起改，第 4 拍沿后键从 `0xffffffff` 变成 `0xbbbb3333`。另外四项首差分别为第 4 拍标签错误、第 5 拍补位泄漏、第 4 拍沿后载荷错误和第 4 拍沿前轮转错误。撤回后恢复签名、源码映射、SV 和完整轨迹。
- 初版生成器 `b16100f2` 每次都带上全部类型声明。只改未选中的 Pair，mixed 的引脚、轨迹及四种输出均未变，却重建全部三个定义。修订 `2a65345a` 把未选布局的声明行置空，并拒绝跨布局依赖。同样编辑和撤回均重建 0 个、复用 3 个定义，仿真计划可复用。这个取舍要求布局彼此独立，不能外推到任意泛型。

## 同步改两个文件要等多久

[配对测量](../experiments/compile_time/types/measure.py)把调用者和叶的枚举末项在 End 与 Stop 间切换。比较两份直接查询和一份外部类型模板。每个进程预热一次，六种顺序各重复 17 组。计时从两份内存中的源码就绪开始，到编译器返回完整 8 拍回放、调用方解码完毕。包含构造 V1 输入和模板类型绑定，不包含 Python 首次启动、模板文件读取和写回。三份实现每次都重建两份定义，所有轨迹一致。单位为 µs，分别取 102 次中位数和排序后第 97 项。进程峰值取 Xumi 的 VmHWM，不含 Python。

| 逻辑 CPU | 普通查询 P50 / P95 | 普通重复 P50 / P95 | 试用模板 P50 / P95 | 其中类型绑定 P95 | 三进程峰值各自最大值 KiB |
| --- | ---: | ---: | ---: | ---: | --- |
| [8](../experiments/compile_time/types/window8.json) | 164.083 / 175.659 | 165.616 / 178.916 | 230.237 / 245.391 | 64.120 | 6128 / 6100 / 5980 |
| [13](../experiments/compile_time/types/window13.json) | 167.430 / 176.311 | 168.592 / 177.903 | 235.147 / 250.390 | 66.275 | 6116 / 6024 / 6008 |

两次试用模板等待的 P95 都超过同窗两份普通实现较大值 5% 的风险线，分别多 66.475 µs（+37.15%）和 72.487 µs（+40.75%）。本例每次都扫描替换模板的局部类型，单独测得的绑定时间与额外等待接近；不同阶段的 P95 不能直接相减归因。两次采集串行、系统未隔离。这是外部生成路径的成本，并非 Rust 原生类型参数的性能预测。

**采用决定。** 只按位宽变化时直接用布局查询或数值函数。类型模板适用于可枚举且共同演进的结构，需要额外的生成步骤，保留在实验目录。任意调用方类型、递归构造、动态生成字段和声明导入不在本例范围。若将来有不同工程确实需要接受开放类型集合，并能保证类型身份、来源、失效边界，再另行验证。现有对照和注错是公开工程证据，不能替代未参与设计的保留工程和独立修改。

## 从仓库根复核

使用基线 `5b30046c`、开发版 `26f2e6d7`、[验证器](../experiments/compile_time/types/__main__.py) `3be3d569`。需 Python 3.11+、Rust、Icarus 12.0 和 Yosys 0.52。计时另需 Linux、procfs 与可用的逻辑 CPU。

```sh
set -eu
work=$(mktemp -d)
for rev in 5b30046c 26f2e6d7; do
    mkdir "$work/$rev"
    git archive "$rev" Cargo.lock Cargo.toml build.rs src examples | tar -x -C "$work/$rev"
    cargo build --locked --release --bin xdl --manifest-path "$work/$rev/Cargo.toml"
done
old="$work/5b30046c/target/release/xdl"
new="$work/26f2e6d7/target/release/xdl"
d=experiments/compile_time/types
python3 -m unittest experiments.compile_time.types.test_specialize
python3 -m experiments.compile_time.types.specialize Mark > "$work/frame_mark.xdl"
"$new" "$d/flow/stream.xdl" --lib "$work/frame_mark.xdl" --emit signature
python3 -m experiments.compile_time.types "$old" "$new" > "$work/report.json"
diff -u "$d/results.json" "$work/report.json"
for cpu in 8 13; do
    taskset -c "$cpu" python3 -m experiments.compile_time.types.measure "$new" > "$work/window$cpu.json"
done
```
