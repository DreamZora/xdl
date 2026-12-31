# 第 92 阶段 · 标准库候选兼容性与组合执行

固定旧根 `601edc18:stdlib` 和[候选根](../experiments/stage92/candidate/) `9f303f4d:experiments/stage92/candidate`。首轮核对三个组件同时接入时的行为，单项收录由各自工程证据决定。完整修订、程序摘要、锁、来源和逐项结果见[冻结候选](../experiments/stage92/integration/results.json)、[只更新掩码](../experiments/stage92/integration/adoption.json)和[正式库](../experiments/stage92/integration/release.json)三份归档。

**旧工程无需修改调用代码。** 使用 `std.numeric` 的工程若采用本轮候选，需要更新依赖锁。回退时同时恢复旧库和旧锁。仅扩充同一逻辑库的索引也会改变锁和构建缓存键。

## 升级与回退

[旧工程 LimitStage](../experiments/patchkit/examples/std/LimitStage.xum) 只用 `XStored`、`XNarrow`、`XExtend`。保持路径、清单、源码、激励和程序不变，原地更换库根。新旧两次写锁后都查带缓存与无缓存构建，再回退并命中原有缓存。

- 两个方向各试默认验锁和严格验锁，各含有缓存及无缓存两种情况。8 次均拒绝陈旧锁，报 `E_LOCK`，工程与缓存内容不变。
- 库来源从 5 项变为 6 项。`std/numeric.xdl` 的摘要改变，新增 `std/XRoundEven.xdl`。逐文件检查锁及 netmap 的来源摘要。`std.bits` 与 `std.queues` 未导入，均不在锁中。
- 新旧签名、IR、Verilog、SystemVerilog、RTLIL、门级输出和去掉来源表的 netmap 相同。仍只有顶层与三个子模块共 4 个可达定义。10 行激励、全部可见输出和预期一致，未增加参数提示。

[Blend](../experiments/stage92/integration/Blend.xum) 依次执行补码舍入、逐位替换、使能延迟。用 `--library-root` 和逐键 `--library` 接入同一组索引，V1 完整结果相同。另去掉三行导入和对应限定名，保留行号，用 `--lib` 逐个传入成员源码。三种入口逐一核对源路径，顶层签名其余部分和 64 行执行结果相同。两版程序都拒绝缺根的 `E_IMPORT` 和两个方向叠加同名试验根的 `E_LIBRARY`，位置均在首行导入。

## 修改参数与执行引擎

令输出宽度为 `B = W - F + 1`。[参考模型](../experiments/stage92/integration/__init__.py) 对有符号输入按绝对值取商和余数，中点选偶数，再合并掩码位。复位清空队列，暂停时保持，推进时传入数据或空位。另用有理数舍入、逐位选择和推进历史[交叉检查](../experiments/stage92/integration/test_integration.py)，覆盖复位丢弃、有效停顿、空位和交付。每组 64 行均查沿后，首行不要求沿前，其他 63 行还查沿前。

| 顺序 `(W,F,N)` | 持续会话相对上次的变化 | 未覆盖参数提示 |
| --- | --- | --- |
| (10,3,2) | 初次构建 4 个定义 | 无 |
| (10,3,1)、(10,3,4) | 只改延迟，均复用舍入与合并，重建延迟和顶层 | `pipe` |
| (11,3,4)、(11,4,4) | 先改 W，再改 F，B 分别为 9、8，均重建 4 个定义 | 首次三个子模块，随后 `rnd` 和 `pipe` |
| (2,1,1) | 最小输入宽度，重建 4 个定义 | 三个子模块 |
| 回到 (10,3,2) | 重建 4 个定义 | 无 |

普通版解释、启用 LLVM 的解释和显式 ORC 各跑 6 组不同输入，每种模式 384 行。每次编辑对照独立新进程，随即重复请求，重用计划并从初态重放。逐项核对七种产物、提示、引擎标识和波形。重复和切回不另算覆盖。合法的未覆盖参数仍可执行，提示为 `N_UNVERIFIED_PARAMS`。

- 令 `F = W = 10` 和 `N = 0` 分别触发 `E_CONSTRAINT` 和 `E_PARAM`，恢复原请求无需重建。把 `valid_in` 错接到同宽 `advance` 时，前 7 行相同，第 8 行沿后 `valid_out` 应为 0、实际为 1，报 `E_MISMATCH`。这里由执行预期识别故障。修复后只重建顶层。
- `(129,3,1)` 的 64 行在两版解释器均通过。ORC 在 `Blend.rnd` 明确拒绝超过 128 位。普通版显式请求 ORC 则在 `Blend` 提示缺少构建特性。两次均为 `E_TARGET`、空轨迹，重新请求解释才有结果。拒绝仅计入保护检查。

## 收录前后分开核对

相对冻结候选，中间版只替换 [XMaskMerge](../experiments/stage92/mask/optimization/std/XMaskMerge.xdl)，正式版再采用[先截取保留段的 XDelay](../experiments/stage92/delay/optimization/std/XDelay.xdl)。测试按路径和摘要核验整个待测根，拒绝误用原掩码或原延迟线。组合测试通过临时符号链接读取待测根，保持导出文件内的路径稳定。另直接传入正式库的绝对路径，核对两版程序的 netmap 所列 8 份库来源、顶层源码、签名和波形。升级和回退仍在隔离工程中复制来源并原地切换。

V1 在正式根的绝对成员路径上分别覆盖旧掩码和旧延迟线。每次先覆盖为旧实现，切换到新实现，原样重复，再撤回。两版解释与显式 ORC 都用独立冷进程核对每次产物和 64 行波形。源码摘要和 IR 随编辑变化，子模块签名与延迟线的 `stages` 状态身份保持不变。切换及撤回只重建变更成员与顶层，保留另两个定义。只有原样重复能复用执行计划。V1 按[词法路径](stage-54roots.md)匹配覆盖文件，传入的绝对路径须与该次请求的库根对应。

原先 6 个参数点的观察值、诊断、宽值重试和复用范围均保持一致。掩码结构与来源发生变化，分别保留两版组合产物摘要。在相同编译器下，新旧根的 `LimitStage` 产物仍一致。编译器修订 `8896eae0` 为其 `slot.data_in` 拼接添加了显式 9 位转换，跨构建时 SV 文本及其 netmap 列号成对变化。复测只接受两份档案中实际记录的配对，混用一新一旧会失败。

### 消除可避免的临时位宽

`B = W - F + 1` 位数据加 1 位有效标志组成一帧。原延迟线先在全部状态后面拼接一帧，再丢掉最早一帧。状态需要 `(B+1) × N` 位，中间值需要 `(B+1) × (N+1)` 位。中间版用 `F=3, N=1` 在逐位选择和向量实现的分界两侧复测。两版程序的解释器各通过 9 × 64 行常规轨迹，ORC 只通过 7 × 64 行。64 位和 65 位数据都在 `Blend.pipe` 触发临时值超宽。

正式版 `34b3450e` 在 N=1 时直接采用新帧，其余配置只保留 N−1 帧再拼接。暂停、复位、空泡和输出规则不变，`@verified` 仍只有 `W=8,N=2`。逐组读取 IR 检查寄存器名称、状态位宽和节点最大宽度。表中 N=2 的两行在正式版新增，同时以 V1 覆盖为旧延迟线复测。旧版分别在 192 位拼接节点和 130 位状态上首次拒绝，随后显式解释各通过 64 行。

| 输入 W | 数据 B | 级数 N | 原版节点最大宽度 | 正式版节点最大宽度 | 正式版显式 ORC |
| ---: | ---: | ---: | ---: | ---: | --- |
| 65 | 63 | 1 | 128 | 64 | 64 行通过 |
| 66 | 64 | 1 | 130 | 65 | 64 行通过 |
| 67 | 65 | 1 | 132 | 66 | 64 行通过 |
| 65 | 63 | 2 | 192 | 128 | 64 行通过 |
| 66 | 64 | 2 | 195 | 130 | `E_TARGET`，空轨迹，解释重试通过 |

收录修订 `e7146ae8` 中，两版程序的解释器各通过 11 × 64 行常规轨迹，ORC 通过 10 × 64 行。末行的寄存器本身需要 130 位，依然受 ORC 128 位上限约束。另有 129 位输入的独立保护用例，解释器各通过 64 行，ORC 在 `Blend.rnd` 明确拒绝。完整归档与拟收录临时根逐字节相同。

## 旧工程的等待时间

[计时脚本](../experiments/stage92/integration/measure.py) 使用冻结候选与 Linux 默认构建的 V1 会话，`emit=[]`，普通解释，成功请求都查相同的 10 行激励。新进程从创建前开始，常驻从发送请求前开始，均计到读回、解析和校验。常驻先用一次不计时的正确请求预热，然后循环原样重放、将 `clipped` 写成 `clopped`、恢复并更换注释。分别检查计划复用、第 18 行第 15 列的 `E_NAME` 和仅重建顶层。每种操作每根各 101 次，轮换顺序。保留系统文件缓存，与其他任务共用 CPU。

[预跑](../experiments/stage92/integration/pilot.json) 的旧根和候选原样重放中位为 167.15 和 190.34 µs，相差 23.19 µs。预跑的目录名不等长。后续[第一窗](../experiments/stage92/integration/latency.json)和[第二窗](../experiments/stage92/integration/repeat.json)连续采集，用等长目录名。旧根副本与旧根内容一致。独立键对照只在临时目录恢复旧 `numeric.xdl`，将 758 字节的 `XRoundEven.xdl` 改由未导入的 `std.rounding` 索引，所有新增源文件仍在。

| 窗口与操作 | 旧根 | 旧根副本 | 候选 | 独立键对照 |
| --- | ---: | ---: | ---: | ---: |
| 一 · 新进程 | 1224.45 / 1566.77 | 1218.84 / 1525.58 | 1233.44 / 1586.44 | 1205.89 / 1563.76 |
| 一 · 原样重放 | 177.46 / 230.86 | 190.36 / 246.82 | 187.72 / 248.66 | 177.56 / 243.01 |
| 一 · 报错 | 170.35 / 220.21 | 178.51 / 220.93 | 179.51 / 233.76 | 169.75 / 221.58 |
| 一 · 修复 | 221.90 / 276.25 | 224.64 / 284.77 | 225.68 / 289.42 | 217.63 / 289.08 |
| 二 · 新进程 | 1132.03 / 1467.95 | 1143.55 / 1359.48 | 1166.89 / 1377.72 | 1133.98 / 1373.13 |
| 二 · 原样重放 | 168.33 / 210.46 | 170.64 / 216.36 | 178.06 / 226.02 | 168.33 / 213.12 |
| 二 · 报错 | 159.63 / 194.31 | 167.04 / 218.57 | 167.40 / 213.01 | 162.72 / 217.28 |
| 二 · 修复 | 206.50 / 285.20 | 217.87 / 271.30 | 215.58 / 266.11 | 204.96 / 272.05 |

表中单位为 µs，列出中位数与第 95 百分位。候选原样重放中位比旧根多 10.26、9.73 µs，比独立键对照多 10.16、9.73 µs。两窗都有差值，但第一窗两份相同旧根自身相差 12.90 µs。尾部等待也受窗口影响，尚无法将全部差值归因于额外来源。常驻进程峰值取 Linux `VmHWM`，两窗旧根为 5928、6112 KiB，候选为 5816、5932 KiB。样本只描述该工程的端到端等待，不外推到 ORC 性能、综合面积或器件时序。

## 从仓库根复测

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

需要含上述两次修订的 Git 历史、Python 3.11+、Rust 和可用的 [LLVM 21 构建环境](stage-7d3.md)。本机可先用 `source target/p38/env.sh` 选择工具链。先核验离线档案，再用分目录程序重放。

```sh
python3 -m unittest experiments.stage92.integration.test_integration
cargo build --locked --release --bin xdl
CARGO_TARGET_DIR=target/stage92/finalorc cargo build --locked --release --features llvm-orc --bin xdl
python3 -m experiments.stage92.integration
python3 -m experiments.stage92.integration --mask-only
old=$(mktemp -d)
git archive e7146ae8 stdlib | tar -x -C "$old"
python3 -m experiments.stage92.integration --library-root "$old/stdlib"
python3 -m experiments.stage92.integration.measure
python3 -m experiments.stage92.integration.measure --read experiments/stage92/integration/repeat.json
python3 -m experiments.stage92.integration.measure --compiler target/release/xdl --out target/stage92/other.json
```

联测入口可传 `--compiler` 和 `--jit`。项目缓存键包含程序摘要。相同普通版要求缓存键完全吻合，跨构建则报告实际程序摘要，要求新旧根切换导致键变化，仍逐项比对锁和全部行为。默认逐文件比对冻结候选的全部 XDL 路径和摘要，再在临时目录运行。`--mask-only` 临时组装中间版。`--library-root "$old/stdlib"` 读取收录修订 `e7146ae8` 的正式版。后两项需支持目录符号链接。计时命令加 `--pilot --out target/stage92/pilot.json` 可复跑三根预跑。
