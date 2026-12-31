# 已执行但未应答，能否重试？

[Recovery](Recovery.xum) 的三种配置使用相同激励。第 12 行接收端产生一次不可撤销的效果，`total` 变为 1；第 14 行应答前丢失业务状态。控制逻辑不能读取 `total`。若自动重试，可能重复执行这笔操作。

```sh
x=target/release/xumi
"$x" project examples/stage67/xumi.toml --events --matrix
"$x" project examples/stage67/xumi.toml --events --config abandon --emit sv
```

| [配置](xumi.toml) | 预期结果 |
| --- | --- |
| [retain](retain.jsonl) · `MODE=1` | 保留提交位，恢复后补发应答，`uncertain` 保持 0。 |
| [drain](drain.jsonl) · `MODE=2` | 须先冻结并等到 `safe`。本例过早丢失状态，`uncertain` 锁存为 1，`give_up` 无效。 |
| [abandon](abandon.jsonl) · `MODE=3` | 第 17 行 `give_up` 使 `abandoned` 有效。第 18 行接收沿结束该槽，结果仍按未知处理。 |

三组最终都只执行一次。联合复位前，`retain` 的 `uncertain` 在仿真中为未知，综合后可折叠成常量 0；从第 2 行复位沿起比较硬件结果。

[时序预算](budgets.xumt)约束发送时钟 10 ns、接收时钟 20 ns。参照[双时钟时序检查](../stage63/README.md#检查时钟与同步复位)，按配置用 `timing examples/stage67/Recovery.xum -P MODE=3 --timing examples/stage67/budgets.xumt --relation examples/stage63/related.toml` 检查同源时钟场景。
