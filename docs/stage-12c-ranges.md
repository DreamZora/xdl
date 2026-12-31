# 12c　离线核对范围与取偶精度

[反馈 F07、F16](language-feedback.md)在[第三轮分段缩放](../experiments/round3/scaling/README.md)留下了两个未知项。正式版导出的 IR 足以在有限输入域内求出分子范围并定位尾段进位。[范围工具](../xumi_tools/ranges/__init__.py)只读已检查的 JSON，保留显式补码扩展、取偶与限幅。选用穷举以保留比较分支与数据的关联。过大的输入域仍返回未知。

## 查一个信号

从仓库根运行，依赖 Python 3.10+ 标准库和正式 Rust 工具。下面三次检查分别应返回安全、反例和有意回绕。第二次退出码为 1。

```sh
cargo build --release --locked
target/release/xumi experiments/round3/scaling/Strip.xum --emit ir -o target/strip.json
python3 -m xumi_tools.ranges target/strip.json rounded --signed --unsigned phase_q \
  --assume phase_q=0:9 --bits 9 --round-even n:2
python3 -m xumi_tools.ranges target/strip.json rounded --signed --unsigned phase_q \
  --assume phase_q=9:9 --bits 8 --round-even n:2
python3 -m xumi_tools.ranges target/strip.json advance --assume addr=15:15 --intentional-wrap
```

选顶层的局部绑定、输出驱动或寄存器更新。读寄存器时取当前值，不跟随反馈。检查寄存器更新时只看 `next` 表达式，前提是更新沿有效且复位未生效。接受 `xumi-ir-v1` 和 `xumi-project-v1` 顶层，路径 `-` 表示标准输入。

- `--assume 名称=下界:上界` 可重复，每个输入或寄存器旧值一个闭区间。未指定则取该类型的所有二态编码。各来源独立组合，不自动加入跨信号关系或复位可达性。报告的 `domains` 区分调用者前提和类型范围。
- `--signed` 按补码解释数据、等宽加减和结果。控制位仍为 0 或 1。`--unsigned phase_q` 让该来源用无符号数标记输入域。比较始终按 Xumi 原始无符号编码执行，拼接、切片和位逻辑按位执行。显式切掉的位不会自动恢复。检查限幅与缩位前的范围时，应选择缩位之前的信号。
- `--bits` 指定候选位宽，默认取原位宽。`--allowed` 可进一步限制合法结果区间。末级加减经过别名与条件选择仍保留数学值 `exact`，同时检查原宽度的 `actual` 和候选宽度的 `encoded`。加宽候选不能消除已经发生的溢出。`--intentional-wrap` 只接受原位宽的回绕，不能与额外区间或取偶要求混用。
- `--round-even n:2` 要求同一表达式里的 `n / 4` 就近舍入，恰半时取偶。用整数商和余数检查半值，分别记录取偶、原宽编码与候选宽编码对精确分数的最大绝对误差。每项以 `[分子, 分母]` 表示。舍入方式和小数位由调用者指定。
- 默认 `--limit 262144`，先数完整组合数，超限时不采样。中间加减已回绕、依赖子实例或存储读口、补码模式遇到无符号扩位加法等情况也返回未知。分析不跨越实例、未知位和时钟历史，不能代替独立功能检查。

| JSON 状态 | 退出码 | 判断依据 |
| --- | --- | --- |
| `safe` | 0 | 已穷举列出的全部组合，所选检查均通过 |
| `intentional_wrap` | 0 | 有具体回绕点，调用者明确接受。报告保留反例 |
| `counterexample` | 1 | 有具体输入、操作位置和数值。仅对给定前提成立 |
| `unknown` | 3 | 未证明。给出原因，不输出部分范围冒充完整界限 |
| 输入错误 | 2 | 参数、来源、区间或 IR 无效。诊断写入标准错误 |

## 复测结果

[登记](../experiments/range_checks/README.md) `6ce2da1`，实现 `ef3fd8e`、`544ea7f`，[回放](../experiments/range_checks/__main__.py) `fb90dbb`，[原始记录](../experiments/range_checks/results.json) `0aa163b`。使用 `f3d6050` 正式基线，程序 SHA-256 前缀 `86616c44124b`。Python 3.14.4、Icarus 12.0、Yosys 0.52。9 份设计共 30 次检查，13 项安全、13 项有反例、2 项有意回绕、2 项未知。所有分类符合登记条件。两次完整复测的归档逐字节相同。

| 位置和前提 | 结果 |
| --- | --- |
| [Strip 分子与取偶](../experiments/round3/scaling/Strip.xum#L20-L27)，相位 0～9 | W=4 和 5 各 2,560 组，分子 −510～510，取偶后 −128～128，限幅后 −128～127。1,024 个半值均取偶，误差最多 2/4 |
| Strip 相位 9，字节 127 | 第 26 行第 39 列加法将 127 进至 128。9 位正确，8 位译为 −128，相对 510/4 的误差为 1022/4。相位 9 的 256 种输入仅此一项越界 |
| [Strip 更新](../experiments/round3/scaling/Strip.xum#L28-L32) | 任意四位相位会找到 15 加 1 得 16。只允许 0～9 时，暂停和前进共 20 组均保持合法。地址 15 加 5 在四位回到 4，五位可表示 20。五位完整地址域仍存在回绕 |
| [Counter](../examples/counter/next.xum#L7)，清零、使能与 16 个旧值交叉 | 共 64 组，仅旧值 15、未清零且使能时发生回绕。清零时 32 组均为零。故意将使能放在清零之前，旧值 0 且同时置位时得到 1 |
| [FixedPipe](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/dsp/FixedPipe.xdl#L29-L34)，任意 17 位旧值 | 131,072 组中的 64 个值溢出十位。65,471 得 511，65,472 得 512 并编码成 −512。取偶的最大误差为 64/128，写入后的最大误差达 131071/128 |
| FixedPipe 限定为有符号字节乘积加 16 位数 | 旧值 −49,024～49,151 的 98,176 组得到 −383～384。这个输入界由独立算术给出，跨实例的 `total` 仍为未知 |
| [Quant](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/conv/Quant.xdl#L8-L18) | 完整域共 34,359,738,368 组，超限未执行。零偏置通道 4、输入 −128 时精确值 −1.5，输出 −2。大域区间推理另见[第二轮试验](../experiments/round2/ranges/README.md) |

7 份轨迹在解释器、双 RTL、字级和门级 RTLIL 的综合前后共九条路径分别核对。Strip 两种宽度各 2,807 拍，Counter 305 拍。四份故障轨迹只执行到首次差异，九条路径的首差一致。

| 注入 | 首次沿后差异 |
| --- | --- |
| Strip 改用零扩展 | 第 2 拍分子从 −131 变为 125 |
| Strip 恰半一律向上 | 第 3 拍取偶值从 −2 变为 −1 |
| Strip 删除限幅 | 第 11 拍编码从 127 变为 128，即补码 −128 |
| Counter 使能优先 | 第 170 拍计数从 0 变为 1 |

所有输入分析前后的内存图、重新导出的 IR 和四种输出一致。FixedPipe、Quant 本次只做导出及范围检查。未重跑 ORC、器件映射、物理时序或性能比较。公开题只作回归，未新增语言或标准库承诺。

## 从仓库根复测

工程回放另需 Icarus 和 Yosys。不同程序先核对 `compiler_sha256`，再比较各设计的输入摘要、实际报告与输出。归档单测只做离线检查。

```sh
python3 -m unittest discover -s experiments/range_checks -t .
python3 -m unittest discover -s experiments/round2/ranges -t .
python3 -m unittest discover -s experiments/round3/scaling -t .
cargo build --release --locked
python3 -m experiments.range_checks --compiler target/release/xumi --json target/ranges.json
diff -u experiments/range_checks/results.json target/ranges.json
```
