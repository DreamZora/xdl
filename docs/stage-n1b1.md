# N1b.1 · 同钟父子模块直接异步复位

**已通过单时钟层次验收。** 父子可以各自声明具名域、使用不同的端口名，并共用同一时钟和直接异步复位。支持上升沿或下降沿，高有效或低有效。断言立即复位，沿间释放保持复位值，到下一个有效沿按旧值同时更新。本阶段仅验证数字逻辑行为。[上游 PE 及相邻两级](stage-n1b2.md)已在 N1b.2 单独验收。

## 复现与规则

```sh
cargo build --release --locked
target/release/xumi examples/async_hierarchy/Pipeline.xum \
  --lib examples/async_hierarchy/Stage.xum --events examples/async_hierarchy/short.jsonl
```

[父模块](../examples/async_hierarchy/Pipeline.xum)中，`domain pipe = rising(clk) reset async low(rst_n)` 负责末级。[子模块](../examples/async_hierarchy/Stage.xum)中，`domain unit = rising(c) reset async low(clear_n)` 负责前两级的各自状态。两处调用都直接绑定 `c = clk, clear_n = rst_n`。两个实例共享定义，寄存器状态相互独立。`run` 为零时暂停传递，无法屏蔽复位。

| 事件 | 时钟与输入 | 沿后或事件稳定后的 first、second、data_out |
| --- | --- | --- |
| 1 | 时钟初值为 0，尚未复位 | 三路均为 `null` |
| 2～3 | 钟不动，先断言再释放复位 | 0、0、3，两次相同 |
| 4、6、8 | 连续三个有效沿分别输入 1、2、3 | 1、0、0 → 2、1、0 → 3、2、1 |
| 9～10 | 禁止更新，经历一个上升沿 | 3、2、1 |
| 11～13 | 高电平期间复位并释放，再回到低电平 | 立即恢复 0、0、3 并保持 |
| 14 | 有效沿输入 2 | 2、0、0 |

在 `5322130c4602` 的编译器中，短测在 `Pipeline.xum:8:14` 拒绝首个实例，报 `E_DOMAIN`。限制在[层次接线检查](../src/elab/instances.rs)。[展开](../src/sim/hierarchy.rs)已能将子寄存器归入顶层同一域，[事件解释器](../src/sim/events.rs)在所有写入提交前读取旧值。此次复用这些能力和现有四个输出器，没有增加语法、额外同步级或按模块名分支。

## 独立检查与反例

[手写事件及复测命令](../experiments/async_hierarchy/README.md#从仓库根复测)覆盖四组边沿与极性，每组 28 个事件。另查复位和有效沿同时到达、保持跨沿以及暂停期间复位。[结果摘要](measurements/n1b1.json)记录可执行文件与产物摘要。使用 Rust 1.93.1、Icarus 12.0、Yosys 0.52。

| 路径 | 每条路径的正常事件数 | 检查 |
| --- | ---: | --- |
| 显式事件解释器 | 112 | 包含首次未知、沿间脉冲与三个输出的逐事件预期 |
| SystemVerilog、Verilog-2001，各自综合前后 | 112 | 分别按本语言解析，直接重放原文件，再重放综合结果 |
| 字级、门级 RTLIL，各自综合前后 | 112 | 分别读回两种直出，核对触发器、控制引脚和复位值，再重放导出的 Verilog 与综合结果 |

共 112 个独立事件位置，9 条路径合计 1,008 次观察。所有硬件路径都核对父子实际接线和触发器，综合使用 `synth -noabc`。上升沿低有效配置下，第二级绕过第一级时，9 条路径均在事件 4 检出 `second` 预期 0、实际 1。抹掉沿间脉冲时，均在事件 11 检出 `first` 预期 0、实际 3。这些是有限激励差分结果。

[接线与缓存回归](../tests/async_hierarchy.rs)核对父模块实参、子模块域声明和实例路径。时钟错接、沿不合报 `E_CLOCK`。复位错接、极性或方式不合报 `E_RESET`。多域、双沿、锁存、`@async` 入口和 `async_sync` 释放链仍不允许跨层。直接异步复位配合组合子模块已另验。异步复位需使用 `--events`。隐式 `--sim` 和显式 ORC 对此设计报 `E_TARGET`。LLVM 21.1.8 构建的事件解释器短测通过，同步 Blink 的 5 个样本在两种引擎上一致。

**[F06](language-feedback.md) 反馈。** 同一 10 ns 主钟经两处 `c` 都回到 `clk`，四种输出的 `clear_n` 都能追到 `rst_n`。顶层异步复位仍在未约束 I/O 中，`sta=not_run`。沿间脉冲可在数字模型中观察，实际器件的脉宽、恢复和移除时间还要在[目标与时序流程](target-extensions.md)中单独验收。后续跨域释放留给 8c。

## 连续编辑

[编辑脚本与计时边界](../experiments/async_hierarchy/README.md#连续编辑与重放)和[逐轮记录](measurements/n1b1-edits.json)对应同一默认 release 二进制。在 Ryzen 9 7945HX、Linux x86-64、Python 3.14.4 上，预热一次常驻会话，各场景 101 对，交替先后，共 606 对。表中单位为微秒。新进程包含启动，常驻会话复用上次成功的构建。计时从保存后到读完并解析响应。除检查和预期失败外均含 28 个事件的完整重放。

| 请求 | 新进程 P50 / P95 | 常驻 P50 / P95 | 常驻会话的预期结果 |
| --- | ---: | ---: | --- |
| 原样检查 | 869.6 / 1,091.0 | 60.2 / 95.2 | 两个定义复用 |
| 重放 | 959.7 / 1,068.0 | 145.3 / 204.9 | 命中执行计划，首事件仍未知 |
| 子复位值 0 → 1 | 965.5 / 1,178.5 | 181.7 / 248.8 | 重建子定义及父模块，两个实例都更新 |
| 子模块改同步复位 | 873.6 / 1,101.6 | 108.7 / 160.5 | `E_RESET`，拒绝错误连接 |
| 修复复位方式 | 959.6 / 1,068.2 | 139.6 / 214.6 | 复用上次成功的计划，状态重新开始 |
| 恢复复位值 1 → 0 | 962.6 / 1,179.9 | 186.0 / 271.8 | 两个定义都重建 |

冷热结果除缓存字段外逐项相同。此表是两个模块的交互基线，不推算内核吞吐或整个阵列的性能。

## 回归范围

- `cargo fmt --check`、`cargo test --locked --all-targets` 和 `cargo clippy --locked --all-targets -- -D warnings` 通过。默认测试 214 项，测试和 Clippy 另加 `--features llvm-orc`，233 项通过。两组默认跳过的三项规模边界已用 `cargo test --locked --release --test expansion_limits -- --ignored --test-threads=1` 单独通过。
- [6b](stage-6b.md) 210 个事件以及扩充集 89 例、26,718 个事件通过，批量 7 与逐行输出相同。[7a](stage-7a.md) 的 Pair、Bank 以及 44 次会话比较通过。[7b](stage-7b.md) 的 32 项 L0 和 48 次会话比较通过。[8a](../experiments/stage8a/CLOCKS.md) 时钟、层次与 UART 的两种直出综合前后通过。
- [N1a](../experiments/mac/README.md) 的树形与逐位两组分别复测 Mul8 的 65,536 对输入、Mac1 和 Mac2 各 4,096 拍。此次未运行上游 PE、完整 MCU 或器件时序流程。

```sh
python3 -m experiments.stage6b --compiler target/release/xumi
python3 -m experiments.stage6b.check_extra --compiler target/release/xumi --batch-size 7
python3 -m experiments.stage7a --compiler target/release/xumi
python3 -m experiments.stage7b --compiler target/release/xumi
python3 -m experiments.stage8a.clocks --compiler target/release/xumi
python3 -m experiments.mac --compiler target/release/xumi
```

另验引擎边界时，在 Linux x86-64 安装 LLVM 21 共享库并提供 `llvm-config`，单独构建，保留默认二进制。下方异步事件请求使用解释器。把它改为 `--engine orc` 应报 `E_TARGET`。将 `--events` 换成 `--sim` 后，两种引擎都拒绝该设计，不能悄悄转为事件解释。同步 Blink 可分别用两种引擎核对。

```sh
cargo build --locked --release --features llvm-orc --target-dir target/n1b1/orc
jit=target/n1b1/orc/release/xumi
"$jit" examples/async_hierarchy/Pipeline.xum --lib examples/async_hierarchy/Stage.xum \
  --events examples/async_hierarchy/short.jsonl --engine interpreter
"$jit" examples/blink/next.xum -P CLK_HZ=18 -P BLINK_HZ=3 --sim examples/blink/short.jsonl --engine orc
```

按提交追溯，`1c81e9bc1b66` 固定最小例，`c49d09516290` 实现层次检查，`111fadc1b9ff` 记录四种输出，`814f4d1ad329` 记录编辑回归。
