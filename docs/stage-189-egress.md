# 输出垫的传播时间已计入寄存器发射弧

当器件资料给出寄存器时钟脚到外部 PAD 的**整体**延迟，而输出端口只表示同一导体的边界时，在 schema 2 的[逐角时序表](stage-189.md)声明谁付了这笔代价。下面的 `store` 是具体寄存器模式，`state` 是其物理 Q 脚，`sense` 是输出模式的物理输入脚：

```toml
[scenarios.corners.slow.cells]
store.tcq.state = [5, 25]
transmit.comb.sense.PAD = {included_in_tcq = "store"}
```

`scenarios.source` 应说明测量范围。工具核对接线和计费，不能从接线推断测量范围。若只有到 Q 的延迟，仍须另给垫弧的正数范围；资料不足就保留缺项。两种写法互斥。`[0, 0]` 仍非法。普通逻辑弧、输入垫、开关及原来的理想时钟估计都不接受这项声明。

- 制包时拒绝未知归属、非寄存器模式和错误引脚。实现后从该接收脚反查实际驱动，必须是指定模式的 Q，且路径不经过任何开关。即使开关缺测或总延迟为零也不能跳过。换源、换模式或改走开关后，垫弧报缺。
- 逐角分别取建立所需的最大值、保持所需的最小值。若仅有 `store.tcq.state = {max = 25}`，建立可用，保持缺发射与垫弧。没有输出约束时仍缺外部预算。缺项阻止显式选档交付。
- 查 `timing_analysis.scenarios.corners.slow.checks` 中相应输出的 `path.arcs`。发射弧计入原值，垫弧仅在该侧有依据时给出 `delay_ps: 0`；其 `included_in_tcq` 对象记录 `mode`、发射单元号 `cell` 与物理脚 `pin`。零表示无额外计费，并非导体被测为零。

## 复验

按[预登记](../experiments/stage189/egress.md)复核双角十二项余量。直连时不再选择 exit，单字节镜像由 `0f` 变为 `0b`。在 Actions 选 `pir` 核对 [Rust 反例](../tests/fabric_scenarios.rs)，选 [`physical-kits`](../experiments/through197/kits/README.md#在-actions-运行) 用[独立检查器](../experiments/stage189/egress.py)分别验证普通版与静态 ORC 版的直接输入、缺侧、改线、外部缺约束、选档拒绝和编制包恢复。沿用[条件弧反例](studies/pir-regressions.md)的覆盖原则：缺项不得减少检查目标。这里的公开样本不证明[实物输出](stage-194-eg4-timing.md)已有外部窗口或可签核。
