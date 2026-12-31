# 第一阶段验收记录 · 带类型的硬件 IR

**已完成。** 以 `2a5d33c40f83` 为迁移前基线，三种语法共用同一份单模块硬件中间表示。原有编译命令继续生成 SystemVerilog。新增的 JSON 输出和二态测试求值器都能直接读取已检查的节点。阶段目标见[实施次序](studies/README.md#推荐实施次序和验收)。

## 开发版的类型版本

含有符号硬件字的模块使用 `xumi-ir-v2` 和 `xumi-signature-v2`。工程中有这样的定义时，外层使用 `xumi-project-v2`，无符号子模块仍使用 v1。逐个检查定义和类型，不要从顶层版本推断所有字段的符号。常量和仿真数据仍传非负位型；会话与源码映射格式独立于硬件图版本。见[读取与迁移](stage-104-tools.md)。

具名数组保留 `layout.shape` 和 `layout.element`；元素只在边界按位串传输。带载荷形参的定义在签名和 IR 中保留 `type_parameters`。仅按总宽度或生成名比对会丢失布局信息。用 [`xumi diff`](stage-113.md) 比较两份独立展开的工程；结构差异既不等同于行为差异，也不是布局布线数据。

## Rust 中的位操作与全积

[移位和位串重复](../src/elab/word_ops.rs)在展开时构造定宽切片、拼接及选择节点。重复次数是静态值，移动距离可以是信号。算术右移的填充始终取最初的符号位。

[全积](stage-50.md)使用 `Op::Binary` 的 `Bin::UMul` 和 `Bin::SMul`，分别从两个输入节点读取 A、B，两个 `uint` 的结果类型为 `uint[A+B]`，两个 `sint` 的 `SMul` 为 `sint[A+B]`。运算节点有独立源码位置。解释器可使用多精度，ORC 将输入零扩展或符号扩展到结果宽度后相乘，保留每个值最多 128 位的限制。字级 RTLIL 发射带两侧位宽和符号参数的 `$mul`。

[直接门级](../src/rtlil/bits.rs)按列生成部分积，补码使用取反和常数修正。用 Dadda 树逐层压缩到两行，末级进位对数超过 16 时使用 Brent–Kung 前缀。直接门级每个定义共用 1,048,576 位展开预算。先计入存储展开、信号和节点，再为每个全积扣除 A×B 位部分积。总量超限在分配门网络前拒绝。面积与真实路径另行测量。

## Rust 中的存储节点

[8b](stage-8b.md) 在 [Rust 硬件图](../src/ir.rs)中为每个存储声明保留字宽、深度、域、镜像、读端口及可选写端口。`Role::Memory` 指向存储索引。只有 `read_now` 的地址形成组合依赖。写口和同步读的操作数都在有效沿前取样。层次展开保留实例前缀并重排全部操作数，多个运行实例只共享不可变的初值和指令。

对[三字 ROM](storage.md#rust-存储与镜像)执行 `--emit ir`，从定义内的 `memories.table` 找到 `width_at`、`depth_at` 和 `init_at`。`initial_sha256` 按地址升序对每字补齐到 `ceil(width/8)` 字节的小端序列求摘要，无初值时为 `null`。`--emit netmap` 中的 `images` 对每个可达镜像的原始文本求摘要。只改注释也会使旧映射失效。见[四种输出定位测试](../tests/storage_maps.rs)。

## 从输出追到源码

在仓库根运行。第一条显示 65 位加法的 IR，第二条把双钟电路的 IR 保存到文件。第三条仍输出 RTL。

```sh
python3 -m experiments.syntax examples/adder/next.xum -P W=65 --emit ir
python3 -m experiments.syntax examples/clocks/level.xum --emit ir -o level.json
python3 -m experiments.syntax examples/adder/next.xum -P W=65
```

查看[加法器](../examples/adder/next.xum)的 `signals.wide.bind`，用它的值索引 `nodes`。能看到 `+&` 节点、结果 `uint[66]` 和两个 `uint[65]` 操作数。沿 `args` 找到 `a`、`b` 的引用。运算符位于第 5 行，输入声明位于第 2 行。输出 `carry` 通过 `bit_at` 取 `total` 的第 65 位。把参数改为 1，`sum_out` 的类型仍是 `uint[1]`，`carry` 仍是 `bit`。

## 硬件表示

[编译入口](../experiments/syntax/frontend.py)先处理参数与常量。[类型规则](../experiments/syntax/values.py)在展开期保留自然数，进入硬件运算时按上下文确定字面量的类型，运算结果和连接宽度分开检查。[表达式节点](../experiments/syntax/ir.py)不可变，原始名称到[各目标输出器](../experiments/syntax/outputs.py)才做关键字转义。

| 一份 `xumi-ir-v1` 文件 | 如何读取 |
| --- | --- |
| `source`、`module`、`variant`、`parameters` | 源文件、模块、语法方案、展开后实际参数。层次关系由[项目图](modules.md)保留 |
| `at` | 关键词、标识符或运算符的源区间。行列从 1 开始，`end_column` 不含末端。按字符计列。隐式保持、同步级等生成节点指向触发生成的源标记 |
| `nodes` | `id` 等于数组下标，`args` 按操作数顺序指向较小的编号。同一对象共享一次。编号只在本次导出内有效 |
| `signals` | 名称映射到角色、类型、位宽、声明位置、所属域和表达式根。组合绑定用 `bind`，寄存器用 `next` 与可选 `reset_value`，输出用 `drive` 或锁存的 `follow` |
| `domains`、`latch`、`sync_level` | 记录触发源、有效沿、复位方式和极性、释放级数、透明电平及同步链。单域简写使用 `default`。无时钟归属的组合端口和控制端口的 `domain` 为 null |

[第三阶段](storage.md#硬件图与实测)新增可选的 `memories` 和 `channels`。读端口、通道输出和实例输出都可作为信号引用。它们参与硬件图与 RTL 输出，第一阶段二态测试求值器只覆盖首轮电路。其他后端的范围见[第四阶段验收](compiler-evaluation.md#第四阶段输出规划)。

`ref` 的 `signal` 也可指向输入、较早声明的组合绑定或寄存器旧值。寄存器反馈经信号表跨过状态边界。不要沿下一状态把旧值递归展开。常量节点的 `value` 为精确无符号整数，读取大数时需要支持任意精度的 JSON 工具。切片的 `low` 与结果位宽共同决定下标。选择器 `mux` 的参数顺序是条件、真值、假值。

[电路表示](../experiments/syntax/design.py)保留复位和两级电平同步器。异步断言、同步释放的两级延迟属于域契约，具体释放电路由 RTL 输出器生成。[IR 校验](../experiments/syntax/verify_ir.py)在前端完成后核对操作类型、位宽、可读引用、根定义、复位覆盖、采样域和同步级连接。内部不一致报 `E_IR`。源语言本身的错误仍优先使用 `E_TYPE`、`E_CDC` 等诊断。后续若添加修改图的变换，应在变换后重新校验。

`--emit ir` 可以查看 `both`，目标选择留在硬件图之后。生成同一状态双沿更新的 RTL 仍需 `--sim-rtl`。两种选项互斥。JSON 只提供检查和追踪，目前不提供反向导入、缓存兼容或稳定的跨版本编号。

## 验收结果

| 证据 | 本轮结果 |
| --- | --- |
| [独立二态求值](../experiments/syntax/test_ir_vectors.py) | 直接读取硬件节点。三种语法各 14 种电路、36 组配置，共 11,238 组参考向量通过，包括沿前交付和沿后状态 |
| [外部 RTL 回归](../experiments/syntax/check.py) | Icarus 12.0 对同一批向量全部通过。Yosys 0.52 默认参数综合，按 `next`、`clocked`、`step` 汇总为 512、511、513 个通用单元，均含 95 个触发器，与[首轮结果](syntax-results.md)一致 |
| [等价检查](../experiments/syntax/equivalence.py) | 72 项同拍、相同状态编码的特化对照通过。交换授权输出的负例被拒绝 |
| [时钟专项](clocking.md) | 7 份样例覆盖上升沿、下降沿、同状态双沿、两种透明电平、同钟双状态、双钟复位与漏脉冲。双沿默认报 `E_TARGET` |
| [迁移对比](../experiments/syntax/compare_ir.py) | 108 份特化和 7 个时钟样例共 115 份 RTL 在关闭[源码注释](rtl-readability.md)后与旧版逐字节一致。另查默认双沿拒绝 |
| [图与导出](../experiments/syntax/test_ir.py) | 1,200 项异或链可迭代输出。破坏宽度、引用、跨域或复位信息会触发校验。[重复导出](../experiments/syntax/test_dump_ir.py)核对依赖顺序和引用类型 |

[故障注入](../experiments/syntax/probes.py)先在旧版锁定预期，再在迁移后重放。以下三个错误在每种语法上都能编译，三个方案各自的首个行为差异一致。样本从 1 开始计数。

| 故意修改 | 首个错误样本 | 信号 | 期望 | 实际 |
| --- | ---: | --- | ---: | ---: |
| 交换仲裁器实际输出驱动 | 2 | `grant_a` | 1 | 0 |
| 保持载荷延迟，提前一拍输出有效位 | 3 | `valid_out` | 0 | 1 |
| 65 位加法先回绕再扩位 | 15 | `carry` | 1 | 0 |

二态求值器仅验证组合电路和从已知同步复位开始的单沿电路。未知值、异步复位、锁存及多个时钟的数字行为另由外部测试台检查。超长分频周期使用启动与边界预置测试。上述结果未覆盖任意参数证明、物理时序、原生仿真吞吐和工艺库映射。

## 复现与开销

从根目录运行，Python 3.10+。第一条只依赖标准库，后续外部回归需要 `iverilog`、`vvp` 和 `yosys`。

```sh
python3 -m unittest discover -s experiments/syntax -t .
python3 -m experiments.syntax.check next clocked step
python3 -m experiments.syntax.verify_rtl next clocked step
python3 -m experiments.syntax.equivalence
python3 -m experiments.syntax.probes
python3 -m experiments.syntax.check_edges
python3 -m experiments.syntax.check_clocks
```

旧版比较会加载并运行指定目录中的 Python 代码。以下命令从本仓库已知的旧提交解出临时副本。只核对输出时加 `--rounds 0`。

```sh
baseline=$(mktemp -d)
git archive 2a5d33c40f83 examples experiments | tar -x -C "$baseline"
python3 -m experiments.syntax.compare_ir "$baseline"
```

在 Linux x86-64、Ryzen 9 7945HX、Python 3.14.4 上用 `taskset -c 2` 固定到一个逻辑 CPU。对比 `2a5d33c40f83` 和 `e68a64378419` 的编译代码，使用同一进程、相同旧版源文件、种子 42。先核对所有输出并预热，再交错执行 201 轮。每个样例随机选择哪一版先运行。表中为每轮 14 个默认电路从解析到 RTL 输出的总时间中位数，包含新版 IR 校验，排除进程启动、文件读写、JSON 导出和外部工具。

| 方案 | 迁移前 | 当前 | 增幅 |
| --- | ---: | ---: | ---: |
| next | 2.298 ms | 2.803 ms | 22.0% |
| clocked | 2.457 ms | 2.948 ms | 20.0% |
| step | 2.337 ms | 2.834 ms | 21.3% |

新增图构建与复核带来可测的编译开销。后续优化应保留同等检查强度，分别衡量图构建、校验、输出和增量失效范围。小电路的单进程测量无法预测大型项目的编辑时延。
