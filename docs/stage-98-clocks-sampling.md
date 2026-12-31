# 第 98 阶段　采样沿、锁存关闭与单域复位

**短脉冲需要握手。** 在[双域电平同步](../examples/clocks/level.xum)中，第 24 个事件把源寄存器写成 1，第 27 个事件恢复为 0。目的时钟在这段时间没有下降沿。即使恢复后再过两次下降沿，第 31 个事件的 `seen_out` 仍是 0。把要求改成必须交付这个脉冲，就会收到 `E_MISMATCH`，定位到第 17 行的 `sampled`。相同输入下，第 34 个事件起保持的电平在第 38 个事件到达。需要逐次交付时，可按[事件桥](../examples/storage/event.xum)的就绪信号保持请求直至接受。

[原始错误包](measurements/stage-98/clocks/sampling/pulse.json)绑定 XDL 1.0.1。用当前编译器和下文的外部工具生成同一反例，再单独用 `xumi` 重放。返回 `reproduced: true` 表示复现了预期的失败。

```sh
t=$(mktemp -d)
x=target/release/xumi
python3 -m experiments.stage98.clocks.sampling --compiler "$x" --bundles "$t/sampling" > "$t/sampling.json"
"$x" --replay-bundle "$t/sampling/level-pulse_required.json"
```

## 哪些变化会被检出

按[预登记判据](../experiments/stage98/clocks/sampling/README.md)检查五个电路的 791 个事件。解释器核对输出值和已知掩码，同一批事件在两种 RTL 和两级 RTLIL 共 20 份输出中逐项一致。事件号从 1 开始，观察本次更新后的结果。

| 基线 | 每个电路事件数 | 反例的首次差异 |
| --- | ---: | --- |
| [上升沿](../examples/clocks/rising.xum)、[下降沿](../examples/clocks/falling.xum) | 264 | 调换极性后第 2 个事件未能采样复位，期望 0、实际未知。忽略使能后第 6 个事件错误清零 |
| [高电平](../examples/clocks/high.xum)、[低电平](../examples/clocks/low.xum)锁存 | 102 | 极性反转第 1 个事件就把未知值写成 0。数据取反第 2 个事件出错。若误以为关门瞬间还能采到新数据 1，第 20、18 个事件分别观察到保持的 0 |
| [电平同步](../examples/clocks/level.jsonl) | 59 | 源同步复位改成异步时第 1 个事件提前清零。目的撤销复位后取消同步释放，第 10 个事件提前看到 1。改用上升沿，第 14 个事件仍为 0。要求短脉冲必达，第 31 个事件失败 |

单沿寄存器分别枚举 64 种状态与输入转移。锁存器分别枚举 32 种初始状态和两次门控、数据组合。用真实引脚建立前态，含保持、使能和复位竞争。门控关闭与数据改变放在同一事件，电平透明期也包含只变数据的事件。

[双域向量](../examples/clocks/level.jsonl)另由独立模型逐行核对。源上升沿与目的下降沿在第 17 个事件同时发生，目的只读源旧值，直到第 21 个事件才看见 0。第 39 个事件停钟时目的端异步清零，源仍为 1。第 43 个事件再次断言，重启两沿释放计数，释放后再经两沿于第 52 个事件看到 1。第 53 个事件只断言源同步复位，源第 55 个事件才清零，目的端到第 59 个事件才读到 0。

直接跨域读取 `held` 和取反后读取均在展开时触发 `E_CDC`，分别指向第 16 行第 23 列和第 17 行第 27 列，未执行事件。[逐项首差](measurements/stage-98/clocks/sampling/results.json)还包括 11 处可编译的源码错误及 3 项不成立的行为要求。14 份动态反例在四种输出上也重放至首差，单路合计 116 个事件。16 份错误包都在空目录复现，逐次撤回修改后解释轨迹与原始输出完全相同。

## 完整复测

[采集程序](../experiments/stage98/clocks/sampling/__main__.py)提交于 `fb0d38ac`。本次使用开发版 Rust 程序、Icarus 12.0、Yosys 0.52。先构建默认 release 并将外部工具加入 PATH，再从仓库根执行上方命令。对照归档时只在比较流中调整 `case.xdl` 后缀。

```sh
sed 's/"case\.xdl"/"case.xum"/g' docs/measurements/stage-98/clocks/sampling/results.json | diff -u - "$t/sampling.json"
```

首轮脚本把单次错误请求的退出码 1 当成进程异常，并用 `low` 匹配到了 `follow`。现已按退出码和结构化诊断同时判断，并限定替换到门控声明。外部回放使用[原始电路测试台](../experiments/stage91/state/replay.py)，RTLIL 仅转写 Verilog。没有对综合优化后的时序、亚稳态、建立与保持或恢复与移除作结论。
