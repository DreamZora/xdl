# 第 113 阶段　用 `xumi diff` 查看一次修改改变了什么硬件

只在数据线上加寄存器，有效标记没有一起动。比较[修改前](../experiments/stage113/synth/axis/old.xum)和[修改后](../experiments/stage113/synth/axis/new.xum)的双轴控制器：

```sh
cargo build --release --locked --bin xumi
d=experiments/stage113/synth/axis
target/release/xumi diff "$d/old.xum" "$d/new.xum" --lib "$d/sample_word.xum"
```

报告显示 `register_bits: 17 -> 25 (+8)`，列出新增的 `axis_pair.delayed`，将 `axis_pair.pan_cmd` 的驱动定位到旧文件第 11 行和新文件第 13 行。`pan_cmd` 的寄存器距离由 1 变成 2，`execute` 和 `tilt_cmd` 仍为 1。末行提醒核对对齐关系。是否应该延迟 `execute` 要看它代表哪次交付，工具不凭名字猜测。

## 比较参数、依赖和工程版本

程序分别读取两个完整工程。顶层路径之后，公共选项写在第一个 `--old` 或 `--new` 前，每个标记最多一次，之后的输入选项只用于该侧，直到下一个标记。公共与单侧参数会合并，重复的参数名将报错。用 `--json` 取得结构化结果：

```sh
top=examples/storage/ram.xum
target/release/xumi diff "$top" "$top" --json -P W=8 --old -P D=3 --new -P D=5
```

这次比较的逻辑 RAM 从 24 位变为 40 位，两侧各有 8 位读寄存器。用 `--lib` 指定子模块，`--library-root` 或 `--library` 指定源码库，`--image` 指定初始化内容，`--timing` 指定约束，`--extension` 和 `--extension-lock` 指定扩展包和锁。两侧可以各自提供同名模块，不会串用定义。命令只比较逻辑模型，不接受 `--device` 或 `--select`。普通比较无需 Python、Yosys 或器件包。

完整比较成功退出码为 0，无论有无变化。脚本读 `changed` 判断是否有差异。输入不合法时退出 1、诊断写到标准错误，不输出半份结果。合法但超出已验证范围的参数仍能比较，提示标明属于哪一侧。

## 怎样读取 `xumi-diff-v1`

- **`old` / `new`。** 每侧含 `top`、`metrics` 和按顶层实际引脚名索引的 `outputs`。每个 `outputs[pin]` 给出 `depth` 和 `latency`。
- **`changes`。** 每项含 `kind`、`path` 和两侧的 `old`、`new` 对象；新增或删除时缺少的一侧为 `null`。对象含 `source`、`line`、`column`，行列从 1 开始。按新顶层名和逻辑实例路径显示，按顶层以下的对象名配对。输出端口和驱动分开，子实例实际输入看 `connection`。镜像比较实际字值并给出首个不同地址。时钟约束和 I/O 预算比较精确值。
- **`warnings`。** 两个可比较输出的寄存器距离变化量不同时，给出 `kind=latency` 的提醒。它表示要检查接线和采样关系，不是协议错误判决。
- **`changed`。** 指上述对象或结构指标有变化。[比较器](../src/diff/objects.rs)展开局部别名，在两次构建之间按类型、运算、操作数次序、位段和实际常量匹配整棵依赖图。文件名、顶层改名、注释、行号、局部别名和内部编号不参与匹配。表达式很长时只截短显示；若两段预览相同，另给首个不同操作或操作数。重命名端口、实例、状态等具名边界按删除和新增处理。

### 指标不是综合或时序签核

[结构分析](../src/diff/paths.rs)复用受预算限制的展开图，`instances` 不含根，`definitions` 包含根并对相同特化去重。共享定义的寄存器和存储按每个实例分别统计。显式寄存器、锁存位、同步器、复位释放链、读寄存器、RAM 和 ROM 各自列出。

`logic_ops` 统计展开后硬件图上的运算，包括未消除的逻辑，不计引用、常量、拼接和静态切片。`comb_depth` 是任一组合段的最长运算级数，输出的 `depth` 只看末段。每个运算按一级计算，不把加法器和乘法器当作相同物理延时，也不计存储器内部弧。

`latency` 表示所有非常量输入经过相同数量单沿寄存器时的结构距离，选择信号也要计入。反馈、不同级数汇合、同步器、存储器、锁存、双沿状态、纯常量等不能给出唯一距离时写 `null`。这不是有效交易从请求到完成的等待时间。无结构变化不能证明任意输入下功能等价；逻辑变化也可能被综合完全消掉。

## 实际综合与独立回放

[可选综合入口](../experiments/stage113/synth/README.md)保留原生报告，并通过同一版 Yosys 对两份 SV 分别做通用综合。这里使用 `synth -flatten -noabc`，不代表特定工艺的 LUT、RAM 占用或布局布线频率。

| 修改 | 原生比较 | 实测与反例 |
| --- | --- | --- |
| 双轴控制器只为横轴插拍 | 逻辑寄存器 17→25 位 | 触发器 17→25 位。257 拍对照中第 2 拍沿后 `pan_cmd` 从 37 变成 0 |
| 地址选择器互换同宽输入 | 报告驱动变化 | 两者均为 12 个组合单元、5 级。穷举 1,024 组，第 17 组地址 1→0 |
| 地址选择后异或零 | 运算 2→3 | 仍为 12 个组合单元、5 级，1,024 组输出相同 |
| RAM 深度 3→5 | 存储 24→40 位 | 通用综合展开后，含读寄存器的触发器 32→48 位，组合单元 67→110，最长逻辑链 5→8 |

[独立多站发布题](../experiments/stage113/hold/README.md)中，三站共用一个模块定义。改接 `publish.y.reading` 后，原生寄存器仍为 16 位，综合却将两个相同输入的状态合并，剩 11 位。另一份配对任务中，使用差异报告和使用两份 IR 的两份首稿各通过 201 拍，工具输出分别为 2,836 与 14,084 字节；每组只有一份作答，不能外推 AI 修改效率。

## 复测

[原生入口](../src/diff.rs)冻结于 `55fd13da`。[CLI 测试](../tests/diff_cli.rs)覆盖源位置、作用域、镜像、时钟、长表达式、扩展和错误恢复。[路径测试](../tests/diff_paths.rs)覆盖共享定义、前向引用、混合级数和状态边界。综合与保留题需要 Python、Icarus、vvp 和 Yosys。

```sh
cargo test --locked --test diff_cli --test diff_paths
cargo build --locked --release --bin xumi
python3 -m experiments.stage113.synth.check --compiler target/release/xumi > target/diff-synth.json
cmp experiments/stage113/synth/results.json target/diff-synth.json
python3 -m experiments.stage113.hold.check target/release/xumi > target/diff-hold.json
cmp experiments/stage113/hold/results.json target/diff-hold.json
```
