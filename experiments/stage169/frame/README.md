# 同一批采样帧，四种交付策略

[连续采样器](../../stage168/frame.xum)把仲裁、接收和帧和计算放在同一个时钟域。这里在仲裁和接收之间显式选择结构。每个样本占 8 位，末标随样本放在第 9 位。接收器只在消费端实际交付时累加或清零。额外的 `side` 到 `echo` 是独立的一拍支路。

## 选择与验证

从仓库根执行。同钟三档只用标准根的 [stream.group_arbiter](../../../stdlib/std/stream/group_arbiter.xum)、切断级和流水。换钟档另用 [io.handoff.mailbox](../../stage167/lib/io/mailbox.xum)，在手写和生成清单中均显式传入第 167 阶段的工程库。

```sh
set -eu
x=target/release/xumi
d=experiments/stage169/frame
out=$(mktemp -d)
set -- --library-root stdlib
"$x" wiring plan "$d/cut.json" "$@"
"$x" wiring emit "$d/cut.json" chain "$@" > "$out/frame_path.xum"
"$x" wiring check "$d/cut.json" "$out/frame_path.xum" "$@"
"$x" "$d/capture.xum" --lib "$d/receiver.xum" --lib "$out/frame_path.xum" "$@" --events "$d/cut.jsonl"
"$x" project "$d/xumi.toml" --matrix --events
"$x" project "$d/xumi.toml" --config cross --events --emit sv > "$out/capture.sv"
```

`cut` 应报告路径内仲裁 3 位、反压槽 10 位、两级流水 20 位。加上帧累加器和独立寄存器的 16 位，整个工程共 49 位。四档合计检查 1,514 个电平事件。每对事件先保持时钟低电平，再让一个或两个时钟上升，分别观察握手前的旧值和更新后的输出。第一行复位沿前的未知信号在原生仿真中用 `null` 标注；综合后只对照已知信号。

| 结构 | 满载首延迟 / 容量 | 每项间隔 | SV 综合触发器 / 组合单元 / 最长逻辑级数 |
| --- | ---: | ---: | ---: |
| [直通](direct.json) | 0 / 0 | 1 | 19 / 91 / 17 |
| [切反压 + 两级流水](cut.json) | 2 / 3 | 1 | 49 / 146 / 12 |
| [先给每一路切反压，再仲裁](lanes.json) | 0 / 2 | 1 | 39 / 141 / 18 |
| [单槽换钟](cross.json) | 4 / 1 | 7 | 44 / 113 / 12 |

- 前三档共用[调用方](capture.xum)。`lanes` 可在同一沿收两个来源的样本，`grant` 指示的是缓冲之后的当前选择，不代表两个上游的接收。换到[双域调用方](capture_cross.xum)时，接收器改用 `aux` 和 `arst`，复位须覆盖两域的有效沿。表中换钟延迟和间隔仅指同频同相；另验 2:3 和 3:2 的事件日历。
- [工程清单](xumi.toml)明确选择已生成的普通 Xumi。修改配置后，先在临时目录生成和验证，再替换对应的 `generated/` 文件。以[手写清单](baseline.toml)跑同一命令可对照相同的行为与成本。`hand/lanes.xum` 采用循环实例，内部路径名不同，逐脚行为对照不要求实例名也相同。
- 满载先连续发送 16 项，再验长阻塞和组中空泡。两个来源共 8 帧，均须依序收到帧和 31、124、1、13、90、98、233、236。只在直通档观察到从 `take` 到 `ready` 的组合路径。最长逻辑级数来自 Yosys 展平、无 ABC 的单比特网表，不代表器件频率。

## 复查接线与撤回

[独立模型](oracle.py)按[预登记预算](plan.md)计算输入和预期，不读取接线表。移除尾标时第 7 个事件 `final_item` 应为 1、实际 0；把同宽旁路接到第一个样本时第 4 个事件 `echo` 应为 197、实际 247；受阻的尾样本提前清零时第 70 个事件 `frame_sum` 应为 124、实际 41。前两项分别用逐段合同和[旁路合同](side.json)提前发现，第三项需要运行行为测试。每次撤回均重跑整个矩阵。

[接线反例](../rejections.py)分别互换两路数据和反向就绪，检查诊断中第一个错误端点。再注入组合环、绕过邮箱直连、单段和总状态超限；每项必须拒绝，恢复后重新核对原方案。

宿主复验用 Python 3.10+、Linux bubblewrap、Icarus 12 和 Yosys 0.52。隔离区只提供单个程序、显式硬件输入和库。复测同时比较交付源码和重新生成的结果，逐档对照两种 RTL 和两级 RTLIL 的综合前后行为及成本。`--jit` 传入带静态 ORC 的同修订程序，`--simulation-only` 可跳过外部硬件回放。

```sh
python3 -B -m experiments.stage169.frame "$x" --jit "$jit" > "$out/frame.json"
cmp "$out/frame.json" experiments/stage169/frame/results.json
```
