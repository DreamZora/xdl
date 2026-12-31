# 同拍认领和新脉冲，哪个优先？

[8 路短测](short.jsonl)的第 5 拍认领 0 号中断时，该路又来一个脉冲。沿后 `pending` 仍为 1；第 6 拍再次认领才清零。第 9 拍在 2、3 号同时挂起时先取 2 号，沿后 `winner` 变为 3。

从仓库根运行。[`xumi.toml`](xumi.toml) 声明了子模块和标准库根；两档分别检查 10、7 拍。[65 路输入](wide.jsonl)第 3 拍沿后应选中 64 号。

```sh
x=target/release/xumi
p=examples/irq_scale/xumi.toml
"$x" project "$p" --matrix
"$x" project "$p" --config wide --emit sv > target/irq_bank.sv
```

- [`irq_bank`](irq_bank.xum) 用 `for` 例化 N 个 [`IrqCell`](IrqCell.xum)，用 `array_collect` 从低位到高位收集挂起位，再由 `std.coding.priority_encoder` 在已启用的请求中选择最低编号。`irq=0` 时无请求，不能只看 `winner=0`。
- 脉冲已经同步到 `clk`，屏蔽期间仍记录，同一路重复脉冲合并。每路各有一位挂起和一位使能。非复位上升沿按沿前的 `accepted` 和 `winner` 认领；`configure=1` 时新 `mask` 在沿后生效。同步高复位优先，清除全部状态。
