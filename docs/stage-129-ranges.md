# 第 129 阶段　缩位之前用 xumi ranges 查溢出

[分段缩放](../experiments/round3/scaling/Strip.xum#L23-L27)把分子除以 4，恰好一半时取偶。能否把限幅前的九位结果改成八位？从仓库根运行：

```sh
xumi=target/release/xumi
"$xumi" experiments/round3/scaling/Strip.xum --emit ir -o target/strip.json
"$xumi" ranges target/strip.json rounded --signed --unsigned phase_q \
  --assume phase_q=9:9 --bits 8 --round-even n:2
```

命令返回 1。相位 9 的 256 个输入里，只有 `sample=127` 越界：510/4 = 127.5，取偶得 128。见证指向第 26 行第 39 列的加法。原宽度能写入 128，八位补码只能写成 −128。把 `--bits` 改回 9、放宽到 `--assume phase_q=0:9`，2,560 个组合全部通过，结果在 −128 至 128 之间，1,024 个半值均取偶。

## 如何读报告

`xumi ranges IR.json SIGNAL` 接受原生 `--emit ir` 产生的 v1/v2 模块或工程，`-` 表示标准输入。检查顶层的局部绑定、输出驱动或寄存器更新。引用寄存器时只读旧值；检查更新时假定已到更新沿且复位未生效。结果只覆盖列出的独立二态输入域，不包含跨时钟历史、可达性或未知位推理。

- `--assume NAME=LO:HI` 按来源重复指定闭区间。未指定时穷举该来源的全部编码。`domains` 列出角色、位宽、解释方式和约束来源。
- [`sint`](stage-104.md) 自带补码语义。`--signed` 为旧 `uint` 数据选择补码解释，`--unsigned NAME` 只按无符号编码枚举该来源。比较按检查后的硬件图执行，控制位仍为 0 或 1。
- `--bits N` 给出候选宽度，默认沿用实际位宽。`--allowed LO:HI` 缩小允许区间。报告用 `exact` 保留末级加减的数学结果，`actual` 和 `encoded` 分别按原宽和候选宽度编码。加宽候选不会消除原宽度的溢出。显式截位后不能恢复被丢弃的位。
- `--intentional-wrap` 仅接受实际位宽的回绕，保留首个见证；不能同时指定额外区间或取偶要求。
- `--round-even NAME:N` 检查同一表达式中分子除以 2^N 后最近取偶。分别列出数学结果、实际编码和候选编码相对精确分数的最大绝对误差，格式为 `[分子, 分母]`。`--bits` 和小数位 N 均可指定 1～65,536。
- `--limit N` 默认 262,144。先计算组合总数 `points`，超限时 `checked=0`。子实例输出、存储读口、中间加减发生回绕、对无符号宽加要求补码解释等情况返回未知，不给出部分范围。

| 退出码 | 结果 |
| --- | --- |
| 0 | `safe` 穷举通过；`intentional_wrap` 找到明确接受的回绕 |
| 1 | `counterexample`，见 `witness.inputs`、`witness.at` 和各宽度的值 |
| 2 | 参数或 IR 输入错误，标准错误输出 `E_RANGE_INPUT` |
| 3 | `unknown` 未证明，见 `reason` 及已检查组合数 |

## 兼容与隔离复验

旧 [Python 入口](stage-12c-ranges.md)的参数和报告可直接迁往 `xumi ranges`。原生检查无需 Python、外部 EDA 或源码仓库。复验时，宿主使用 Python 3.11+ 与 Linux x86-64 上的 bubblewrap，仅将本次程序、运行库及测试输入挂入隔离环境。

```sh
cargo test --locked --test native_ranges
python3 -m experiments.stage129tools.ranges target/debug/xumi
```

[原生测试](../tests/native_ranges.rs)覆盖 129 位组合数与见证、混合版本、负半值、中间回绕、错误参数和坏图。[隔离复验](../experiments/stage129tools/ranges.py)从源码重新导出 IR，逐字段对照[原有 30 份报告](../experiments/range_checks/results.json)：13 份安全、13 份反例、2 份有意回绕、2 份未知。另验 [Control](../experiments/stage95/signed/typed/Control.xum) 的 5 项补码检查：预算 63 不足时不采样，升到 64 后三位加法出现 16 次溢出，四位宽加全部通过；全部比较可得 0 或 1，负数与非负数比较的 16 组均为真。
