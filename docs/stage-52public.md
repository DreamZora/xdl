# 52d　两个公开工程与普通源码库迁移

**同一电路结构改用原生声明，16 对正常配置的状态、延迟、综合单元数和逻辑层数全部保持一致。** 静态展开能减少重复接线，也容易隐藏一条过长的组合路径。32 路中断优先选择的循环版有 164 层，同一组原生数据声明换用已有的最低位置位算法后，双 RTL 和字级网表降至 29 层。工程应保留算法选择。

建议优先在重复布局、命名状态、双向接口和重复实例中使用这些能力。P1 的平衡计数树适合在语言稳定后迁移。只有一次拼接的延迟级先保持现有写法。本轮未改动发行库，结论与[保留工程和独立 AI 修改](roadmap.md#第-52-阶段的优先级和验收)分别计入。

## 验证的两个用途

[预登记](../experiments/stage52public/README.md)固定任务、故障、合法参数和检查边界。两组输入均来自既有项目，测试对象是新写的单级处理模块，不含上游图像窗口生成器、真实中断集中器和处理器。普通版使用[外部逐项生成器](../experiments/stage52public/plain.py)，原生版直接用 XDL 特化。各组在同一编译器上复跑两种写法。

| 工程 | 计算及参数 | 独立输入和交付 |
| --- | --- | --- |
| [图像窗口](../experiments/stage52public/PatchRange.xdl) | 取首 1、3 或 9 个像素，分别求最暗、最亮。高字节为最暗值。极差 0、1～31、32～255 对应平坦、缓变、强变化 | [十幅 7×5 图像](../experiments/video/oracle.py)和定向边界。791 拍，接受 468 项，交付 460 项，复位取消 8 项 |
| [中断选择](../experiments/stage52public/ClaimSet.xdl) | 取 1、8 或 32 位使能和待处理快照。优先选最低编号，将选中位和其余请求分开，区分无、单个和多个 | [单组 32 路集中器](../experiments/irq_scale/model.py)及逐位请求、随机对照。1,115 拍，接受 655 项，交付 647 项，复位取消 8 项 |

[独立模型](../experiments/stage52public/__init__.py)分别用像素列表、有效编号集合求期望，再以交易队列判断受阻、替换与排空。每个配置从同步高复位开始，首个复位沿前不要求已知。上升沿前按旧有效值交付，沿后核对新值。两组分别有 202、288 拍输入等待，400、563 次同沿交付与补入。复位取消已进入缓冲的记录，无效输出全零。

两种用途都在构造时命名字段、用 `pack` 定下位序。枚举寄存器把分类值与有效位一起保持。输入端与输出端声明各自的方向，仍用显式方程描述就绪和停顿。模块局部函数分别表示取较大或较小值、按顺序选取有效请求。静态 `for` 与 `if` 特化每一项及第一项，不额外插入时钟周期。即使 N=1，也只展开第一项，不求负索引。

## 语言改写与电路取舍

通用综合采用 Yosys 0.52，执行 `synth -flatten -noabc`。下表各项为**组合单元数 / 最长组合层数**。SV、Verilog 和字级 RTLIL 三路同数，直接门级另列。各行的显式版和原生版分别实测，表内给出相同结果。两套应用每种格式的就绪反向路径均为一层。

| 拓扑 | 参数 | XDL 状态位 → 综合触发器 | 双 RTL 及字级 | 直接门级 |
| --- | --- | ---: | ---: | ---: |
| 窗口极值 | N=1 | 19 → 11 | 61 / 13 | 61 / 16 |
| 窗口极值 | N=3 | 19 → 19 | 250 / 39 | 178 / 28 |
| 窗口极值 | N=9 | 19 → 19 | 844 / 105 | 550 / 64 |
| 中断两种结构 | N=1 | 5 → 2 | 5 / 3 | 5 / 3 |
| 中断逐项 | N=8 | 19 → 19 | 109 / 28 | 109 / 28 |
| 中断紧凑 | N=8 | 19 → 18 | 97 / 19 | 85 / 16 |
| 中断逐项 | N=32 | 67 → 67 | 1,189 / 164 | 1,189 / 164 |
| 中断紧凑 | N=32 | 67 → 66 | 445 / 29 | 349 / 42 |

[紧凑版](../experiments/stage52public/ClaimCompact.xdl)沿用 [XFirstOne](../stdlib/std/XFirstOne.xdl) 的算法。清除最低置位，再用异或隔离该位。在 32 路实例中，逐项选择的前一级结果供下一级使用，直到所有优先级都判完。参数化可以改变项数，不能自动保证平衡。紧凑实现和逐项实现的综合触发器有差异，两版 XDL 的状态量、拍数和复位合同一致。

按非空且不只含注释的行统计，窗口从 25、31、49 行的固定展开源码变为一份 36 行参数化源码。中断逐项从 26、40、88 行变为 35 行。紧凑中断从 23 行变为 26 行，原有写法本身已经参数化。普遍收益是减少外部生成和重复声明，同宽误接仍需独立预期检查。行数不含生成器和测试程序，也不能用于推断阅读速度。

## P1 试迁移

[相同调用者和真实逻辑绑定](../experiments/stage52public/library/README.md)使用原始的 `std.coding` 和 `std.queues`。仅在临时目录替换三个实现。所有未引用库成员仍检查摘要，不额外实例化。计数顶层保留八个字节实例与一级补位实例，延迟顶层保留一个延迟实例。

| 调用 | 参数 | 观测量 | 状态位 / 触发器 | 双 RTL 及字级 | 直接门级 |
| --- | --- | ---: | ---: | ---: | ---: |
| CountTop | W=1 | 2 组 | 0 / 0 | 0 / 0 | 0 / 0 |
| CountTop | W=8 | 256 组 | 0 / 0 | 26 / 11 | 42 / 11 |
| CountTop | W=17 | 132 组 | 0 / 0 | 69 / 16 | 86 / 14 |
| CountTop | W=64 | 226 组 | 0 / 0 | 311 / 26 | 297 / 16 |
| DelayTop | W=1，N=1 | 400 拍 | 2 / 2 | 1 / 1 | 1 / 1 |
| DelayTop | W=8，N=2 | 400 拍 | 18 / 18 | 8 / 1 | 8 / 1 |
| DelayTop | W=13，N=3 | 400 拍 | 42 / 42 | 13 / 1 | 13 / 1 |

[计数树](../experiments/stage52public/library/XPopCount.xdl)及[叶子](../experiments/stage52public/library/XCount8.xdl)用索引展开八个实例和四对输入，仍显式写出平衡归并。两份源码含注释共 23 行降至 17 行。相同结构的双引擎与四格式结果一致，未用线性累加替代树。试迁移有明确的维护收益。

[延迟级](../experiments/stage52public/library/XDelay.xdl)将有效位与载荷命名后打包，源码从 18 行增到 20 行。输出仍须明确指出最后一级的有效位和载荷。三组分别有 64、66、56 拍有效输出受暂停保持，复位各取消 3、2、2 次有效输出。对于仅一次拼接的局部实现，新增类型声明的收益有限。

## 故障、来源及等价范围

冻结程序运行 32 个正常配置和 24 个可编译故障。解释器与显式 ORC 分别核对所有配置，正常完整轨迹一致。Icarus 12.0 对 224 份输出综合前后共回放 448 次。故障以首次不符的样本、相位、信号、期望和实测值验收，双引擎必须同指向实际输出驱动。故障运行于首差停止，诊断指向驱动处不代表定位了唯一故障源。

- 窗口 N=9 的高低值互换在第 2 拍得到 65,280，预期 255。阈值放宽到含 32 在第 6 拍给出类别 1，预期 2。两类工程在暂停时提前更新分类，均在第 3 拍沿后出错。
- 中断 N=8 的优先级错置在第 2 拍得到 32,895，预期 510。竞争误报为单请求同拍检出。普通版只改优先链最后一级，原生版改变整个模板。窗口普通版互换同时影响分类计算，原生版只调换输出。这两种注错只比较预定首差，未要求故障电路同构或后续行为相同。
- 普通库的相邻两位重复、最高字节重复、暂停失效、载荷错位分别在第 2、99、3、5 个样本检出。多次重放不计作独立问题或独立工程。

另有 8 项编译期拒绝。缺字段、字段重复、枚举项拼错、未显式打包、函数参数位型错误、方向反置、索引越界和同宽枚举写成普通整数都被拒绝。[首轮归档](../experiments/stage52public/results.json)中越界只给出内部名 `first$gen$8`，枚举错型报名称错误。[冻结版差量](../experiments/stage52public/frozen.json)补出 `first[8]` 并将枚举错误改成 `E_TYPE`。方向反置在首次错误读取 `src.data` 时报告，仍需回看第 2 行接口方向。

[来源反查](../experiments/stage52public/provenance.py)从正常原生电路的源码、签名、IR、映射与实际输出核对 638 处信号记录，包括 63 个接口引脚、169 个索引展开信号与 61 处组合函数调用结果。双 RTL 注释回到对应 XDL 行列。接口分开查端点和字段声明，函数分开查调用与返回表达式。网表另核对扁平名称和线声明。计数实例保留 `CountTop.unit.chunk$gen$0` 到 `$7` 的八条独立路径。

[二态检查](../experiments/stage52public/proof.py)使用实际回放过的字级和直接门级文件。固定首沿复位，先检查约束存在解，再证明任意初态在复位后两侧输出相同。另在不限定内部状态的条件下，假定本步输出相同，证明下一步在共享的任意输入下仍相同。两项合在一起得到受测参数复位后各步的等价性。窗口三个宽度和中断三档三种对照共 24 对通过。调换窗口数据和反转优先级的 4 个负对照均在三步内找到反例。这里没有把库、四态、全部参数、物理时序或其他后端算入证明范围。

## 复测与版本

[预登记](../experiments/stage52public/README.md)为 `be63846`、`b1b1134`，公开模型 `38a56c8`，工程 `63fde5f`、`af2de3b`，库 `ebfc11f`、`db18abc`。[旧版回放](../experiments/stage52public/legacy.json)为 `ce15e9f`，最初的合并程序测量 `342a88f`，[来源](../experiments/stage52public/provenance.json) `ed5257d`，诊断复测 `df49d48`。旧版 28 条普通写法的完整记录在候选上逐字段一致。首轮与冻结程序各跑两次完整矩阵，版本内两次归档逐字节一致。两次修订之间只有程序摘要和上述两条拒绝诊断不同。

| 修订 | Rust 特性 | 解释程序 SHA-256 前缀 | 加 ORC 程序前缀 |
| --- | --- | --- | --- |
| `11fcf93` | 默认 | `363ed866` | `4ba1ecbf` |
| `62f9b18` | `experimental-native` | `ec93a3af` | `5fad814a` |
| `24df2ba` | `experimental-native` | `59d1a94a` | `8f49cc1e` |

从仓库根执行。Python 3.10+ 的离线检查可直接运行。完整回放需 Rust、共享版 LLVM 21、Linux x86-64、Icarus 和 Yosys。下列构建使用独立目录。已备好冻结程序时可直接令 `xdl=target/p52/frozen/release/xdl`、`jit=target/p52/frozen-jit/release/xdl`，从后三条命令开始。

```bash
set -eu
python3 -m unittest discover -s experiments/stage52public -t .
mkdir -p target
work=$(mktemp -d "$PWD/target/public52.XXXXXXXX")
git archive 24df2ba Cargo.toml Cargo.lock build.rs src examples stdlib | tar -x -C "$work"
export LLVM_CONFIG=${LLVM_CONFIG:-llvm-config-21}
cargo build --locked --release --bin xdl --manifest-path "$work/Cargo.toml" \
  --features experimental-native --target-dir "$work/trial"
cargo build --locked --release --bin xdl --manifest-path "$work/Cargo.toml" \
  --features experimental-native,llvm-orc --target-dir "$work/orc"
xdl="$work/trial/release/xdl"
jit="$work/orc/release/xdl"
python3 -m experiments.stage52public --compiler "$xdl" --orc "$jit" --jobs 3 --compare
python3 -m experiments.stage52public.proof --compiler "$xdl" --compare
python3 -m experiments.stage52public.provenance --compiler "$xdl" --compare
```

首条回放可加 `--quick` 略过硬件，`--json 文件` 保存本次结果。历史修订的主命令分别加 `--legacy` 或 `--first`，旧版证明也用 `--legacy`。主命令比对单列程序摘要变化，其余字段严格核对，包括外部工具摘要。新工具环境可先去掉 `--compare` 另存结果，不覆盖冻结证据。
