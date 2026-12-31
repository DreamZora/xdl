# 第 98 阶段　互斥和计数守恒仍会漏掉错误轮转

[双源单槽](../experiments/stage98/properties/README.md)的 Verilog、SystemVerilog、字级 RTLIL 和门级 RTLIL，在首次同步复位后，均与[独立仲裁参考](../experiments/stage98/properties/formal/check.v)二态等价。**把优先位提前到请求出现时更新，局部互斥和守恒依然能证明，轮询结果却会变。** 只有工程明确规定了谁应先获得服务，才能据此判错。

以[门级反例](measurements/stage-98/properties/formal/gates-rotate.jsonl)为例。第 2 拍接受 A 后，下次应优先 B。第 3 拍两路都请求，下游停顿，没有接受任何新字。错误版仍轮转到 A。第 4 拍下游恢复，两路数据都是零，只查载荷会漏报，沿前的 `grant` 则直接区分 2（B）和 1（A）。

## 已证明的范围

[运行程序](../experiments/stage98/properties/formal/__main__.py)先单独解析两个 RTL 方言。各格式分别读入 Yosys，核对原始端口、5 个状态位和单一上升沿时钟。只在求解副本中将优先位 `favor_b` 引出，不切断驱动。检查逻辑与参考寄存器都留在外部。

1. **复位与归纳。** 初始状态不受约束。第一沿复位后，优先位、占用位和 3 位数据与参考相等。从任意相等状态开始，共用任意输入走一步仍相等。另证相等状态下三个输出逐位相同，包括空槽残留数据及复位期间不生效的组合授权。三项共同覆盖首次复位后的任意长度。
2. **单步安全性。** 从任意二态状态检查授权至多一路、来源有请求、有容量且有请求时必选一路。复位优先清空。否则下一占用量等于旧占用量加授权路数减实际交付量，数据等于被授权字或保持旧值。由此得到满槽停顿时保持、就绪且无补充时一沿排空。本组不读取参考的优先位。
3. **有限展开。** 另对 8 帧共同检查引脚相等和上述两类属性，第 1 帧复位，计分第 2 至 8 帧沿前值。该项只有 7 次受检采样，任意长度结论来自归纳。未假设请求在阻塞时不变或下游最终就绪，不证明无条件活性、未知位、异步事件或物理时序。

## 求解器反例与复测

[逐路结果](measurements/stage-98/properties/formal/results.json)记录了每路 6 项检查和 3 例故障。搜索从无请求的复位开始，随后解除复位。每个反例将 SAT 的输入转换为 JSONL，由[事务模型](../experiments/stage98/properties/oracle.py)独立计算预期。逐帧核对求解器和故障版解释器的沿前值，再核对带检查重放的首次错误。恢复源码后，12 份反例均通过。输入可能不同，四种格式观察到的首差相同。

| [单处改动](../experiments/stage98/properties/mutations.py) | SAT 帧数 | `xumi --sim` 首差（预期 → 实际） |
| --- | ---: | --- |
| [双授予](measurements/stage-98/properties/formal/v-double.jsonl) | 2 | 第 2 拍沿前 `grant` 1 → 3 |
| [同宽数据互换](measurements/stage-98/properties/formal/v-swap.jsonl) | 3 | 第 2 拍沿后 `dout` 2 → 0 |
| [停顿时提前轮转](measurements/stage-98/properties/formal/v-rotate.jsonl) | 4 | 第 4 拍沿前 `grant` 2 → 1 |

SAT 一帧观察沿前值，互换要到第 3 帧才看到错误数据。解释器还能在第 2 拍沿后立即定位。

从仓库根运行，需当前开发版、Python 3.10+、Icarus 12 和 Yosys 0.52。第一条命令重建证明与故障回放，输出到 `target/stage98/properties/formal/`。第二条仅需 `xumi`、工程和标准库，验证修复后的电路。

```sh
python3 -m experiments.stage98.properties.formal --compiler target/release/xumi
target/release/xumi experiments/stage98/properties/Merge.xum --library-root stdlib \
  --sim docs/measurements/stage-98/properties/formal/gates-rotate.jsonl
```
