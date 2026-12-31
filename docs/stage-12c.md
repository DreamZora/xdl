# 12c　缺少目标宽度与局部类型试验

本文保留当时的实现与实测。后续进展见[空表与首读修正](ram-defined.md)。旧结果按[历史选项](../experiments/stage18/README.md)复测。

默认编译器保留原语法，补充缺少位宽、保留字和声明错序的诊断。只有用 Cargo 特性
`experimental-local-types` 构建时才接受局部标注。[F15、F17](language-feedback.md)
在这里复核。[F07、F16](stage-12c-ranges.md) 的范围、舍入、反例与未知单列。
本轮重放公开工程，尚无独立真人修改证据，标注继续留在试验版。

## 类型由谁决定

常量在展开期是自然数。写入已知类型的目标时可以检查范围，移到局部绑定后，
仅凭两个常量无法知道要构造多宽的线。下游的使用点可能有不同类型，不反推位宽。
以下三种写法分别给出有效的目标、缺失的目标和试验标注。

```xumi
// 三个片段分别替换同一模块的主体。cond 是 bit，q 是 uint[W] 输出。
drive q = cond ? 128 : 127

let v = cond ? 128 : 127
drive q = v

let v: uint[W] = cond ? 128 : 127
drive q = v
```

- 第一种由输出确定宽度。第二种在两版均于 `?` 报 `E_TYPE`，提示把选择放回有类型的赋值处，
  或让一个分支具有硬件类型。与 `+%`、`+&`、比较等二元操作区分，后者至少需要一个有类型的
  操作数。即使写成 `let v: uint[8] = 255 +% 1`，试验版仍在 `+%` 拒绝。
- 第三种在默认版于 `:` 报 `E_SYNTAX`。试验版只允许 `let` 标注 `bit` 或 `uint[展开期表达式]`。
  [展开器](../src/elab.rs)复用寄存器更新、输出驱动和存储端口的类型检查。
  嵌套选择继承结果目标。零宽、硬件量参与定宽、`bit` 与 `uint[1]` 混用、
  扩位加法结果接到较窄类型以及常量越界都拒绝。标注产生普通组合绑定，
  保持引用顺序和时钟域归属，未引入有符号类型、截断、隐式转换、寄存器或新字面量后缀。
- 不想重复表达式时，默认版仍可借现有数据线构造同宽零，如 `let zero = wide & 0`。
  标注可消除这条额外数据依赖。若工程使用四态仿真，仍需核对未知位和综合前后差异。

## 基线与诊断

在 `f3d6050` 上先运行 `git apply --check experiments/round2/widths/front.patch`，
重现 [8c 后的首次失败](../experiments/round3/scaling/first.json)，拒绝位置仍为
`src/elab.rs:284`。当前展开器在本地绑定前还要预处理实例连接。保留此流程和原补丁，
单独在解析、绑定节点与展开分支中加入特性门控。提交 `23b01d2` 补诊断，
`197922a` 接入局部类型，`0d3df23` 补寄存器改名建议。

| 对照输入 | 基线首错 | 本版结果 |
| --- | --- | --- |
| [第二轮 26 题](../experiments/round2/widths/front.py) | 全部拒绝 | 默认版错误码、词元和区间全部相同。试验版只接受 `local` 与 `branches`，其余 24 题按码和词元拒绝，包括原版补丁接受的 `128u8` |
| [Strip](../experiments/round3/scaling/Strip.xum) 将内层零改成无类型常量 | 22 行 53 列的内层 `?` 报 `E_TYPE` | 指出选择缺少目标。标注 11 位后，偏置写 2048 在 21 行 44 列报 `E_RANGE` |
| Strip 步长改成 `let stride: uint[W] = 5` | 不接受标注 | 同一源码适应 W=4 和 5。改宽到 5 却把步长固定为 4 位，在 28 行 28 列的 `+%` 报 `E_TYPE`。W=2 时在 27 行 31 列的 5 报 `E_RANGE` |
| [四个命名冲突](../experiments/round2/names/README.md)与 Strip 的 `step`、`pos` | `E_NAME`，只说明需要标识符 | 六个原区间保持不变。提示保留字和可用名字，按建议替换的硬件图仅名称和对应列位置变化 |
| Strip 第一个 `next` 后插入 `let` | 32 行 9 列报 `E_SYNTAX`，只说期望右花括号 | 同一位置补充应移至 31 行 9 列的 `next` 前。另验 `drive` 后插入 `inst`、`let` 和 `next` |

建议名按词元扫描整个模块，包括后面的声明与引用，不把注释算作占用。
先试 `_data`，有冲突再试 `_data_1`、`_data_2`。只在局部绑定、寄存器或端口声明
给出建议，端口另提示检查调用方。没有自动改写、全工程可用性保证或保留集放宽。
[第二轮命名运行器](../experiments/round2/names/runner.py)精确匹配旧诊断文本，
仍用旧二进制复验。新诊断由[本轮入口](../experiments/stage12c/front.py)核对。

## 独立回放

[运行器](../experiments/stage12c/__main__.py) `1073cf9` 使用 [原始判据](../experiments/round3/scaling/oracle.py)
和 [量化规格](../experiments/conv/quant/Spec.v)。[原始记录](../experiments/stage12c/results.json)
与[离线检查](../experiments/stage12c/test_archive.py)在 `4b54553`。用 Rust 1.93.1、
LLVM 21、Python 3.14.4、Icarus 12.0、Yosys 0.52。从 `f3d6050` 只叠加上述前端修改，
避免把并行的执行器与时序变更计入此项。基线、默认版、试验版和试验版 ORC 的二进制
SHA-256 前缀分别为 `86616c44124b`、`35c97c759c85`、`be8325ab36a1`、`7f55992a30a9`。

十组旧写法包含下表八个配置和两个合法通道（事件桥、异步 FIFO）。
基线、默认版与试验版的 IR、netmap 和四种输出逐字节一致。原写法与改写版的
数值重放均使用本轮试验版，解释器或显式事件对照独立预期。Quant、Strip 另验 ORC，
带存储的工程核对 ORC 明确拒绝。两种写法各八组、每组四种输出综合前后分别检查，
共 128 次硬件重放，120 次匹配。其余 8 次逐位核对下述已知差异。未按重复写法累计独立输入数。

| 工程与输入 | 每种写法 | 综合结果和限制 |
| --- | ---: | --- |
| Quant，34 位零 | 14,192 组 | IR 从 84 个节点降到 82 个。双 RTL 与字级各 720 个组合单元，门级 422 个，均无状态。两种写法共 16 次二态 SAT 证明通过 |
| Strip，W=4 与 5 | 各 2,807 拍 | 沿前沿后核对，分别为 42 与 44 位状态。双 RTL 与字级分别 200、205 个组合单元，门级 146、148 个 |
| ScaleLog，W=4 | 2,807 拍 | 两版都含 128 位存储，综合后各 157 位状态。双 RTL 与字级 484 个组合单元，门级 430 个。读旧值与部分掩码按位核对 |
| 深度 3 RAM，8 位写 128/127、9 位写 128/127、9 位预写满后写 128/127、9 位写 384/127 | 分别 114、114、117、114 拍 | 综合后分别 32、32、32、36 位状态，第二组有已知差异 |

**F19 仍有反例。** 9 位 RAM 写入值为 128 和 127 时，最高位只能写零。
未预写满的配置中，原写法与标注写法各四路综合后读口均从第 2 拍沿后至第 4 拍沿前，
连续四次将预期的 `xxxxxxxxx` 变成 `0xxxxxxxx`。单独检查完整轨迹，只接受这四处差异。
预写满和让高位可写 1 的两项对照均匹配。不能将未写位视为已初始化，也不能据此推断
器件资源或时序。此处只验证局部类型迁移和既有反例，未重新执行第四轮人机实验。

### 回归范围

隔离构建的 `cargo test --locked --all-targets` 在默认、试验、试验加 ORC 三版
分别通过 291、294、313 项，Clippy `-D warnings` 均通过。各版按已有标记跳过
三项容量保护和两项需外部导出向量的存储专项。

默认和试验 release 各通过第五阶段 52 项检查。补充验证在每版的两种 RTL 上各跑
36 个配置、3,746 组向量、190 组嵌套位宽，以及综合前后的 38 组拼接。
第二轮类型、命名与第三轮缩放共 22 项离线回归通过。并行集成时，首次全量试验版
测试遇到两项尚未接通的会话流测试。接通后在共享工作区重跑 `local_types`、
`stream_trace`、`storage_front`、`channel_front` 和 `error_context`，默认版 25 项、
试验版 28 项全部通过。

## 从仓库根复测

默认和试验版使用不同输出目录。需 Git 历史、Rust、Python 3.10+。去掉 `--quick`
需要 Icarus 与 Yosys。完整归档还包含 ORC，需 LLVM 21 的共享库和 `llvm-config`。

```sh
cargo test --locked --test local_types
cargo test --locked --test local_types --features experimental-local-types
python3 -m unittest discover -s experiments/stage12c -t .
work=$(mktemp -d)
git archive f3d6050 Cargo.toml Cargo.lock build.rs src examples tests experiments | tar -xf - -C "$work"
cargo build --manifest-path "$work/Cargo.toml" --locked --release --bin xdl --target-dir "$work/base"
git archive 0d3df23 Cargo.toml src/elab.rs src/elab/expr.rs src/elab/memory.rs src/syntax.rs \
  src/syntax/parser.rs src/syntax/parser/timing.rs tests/local_types.rs | tar -xf - -C "$work"
cargo build --manifest-path "$work/Cargo.toml" --locked --release --bin xdl --target-dir "$work/default"
cargo build --manifest-path "$work/Cargo.toml" --locked --release --bin xdl \
  --features experimental-local-types --target-dir "$work/typed"
python3 -m experiments.stage12c --baseline "$work/base/release/xdl" \
  --compiler "$work/default/release/xdl" --candidate "$work/typed/release/xdl" --quick
LLVM_CONFIG=llvm-config-21 cargo build --manifest-path "$work/Cargo.toml" --locked --release --bin xdl \
  --features experimental-local-types,llvm-orc --target-dir "$work/orc"
python3 -m experiments.stage12c --baseline "$work/base/release/xdl" \
  --compiler "$work/default/release/xdl" --candidate "$work/typed/release/xdl" \
  --orc "$work/orc/release/xdl" --json target/stage12c.json
for build in default typed; do
  python3 -m experiments.stage5 --compiler "$work/$build/release/xdl"
  python3 -m experiments.stage5.check_extra --compiler "$work/$build/release/xdl"
done
```

`--quick` 仍检查四格式输出与原始诊断，缩减量化和分段输入，跳过外部硬件与 SAT。
复核当前工作区时，可用本地源码替换第二次归档步骤的试验源码，基线保持不变。
