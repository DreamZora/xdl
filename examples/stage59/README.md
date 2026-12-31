# 端点复位的乘法流水

上升沿 n 接收 8 位输入，n + STAGES + 1 沿交付完整乘积。`MODE=1` 用
`umul`，`MODE=2` 用 `smul`。输入与结果寄存器同步清零；中间
`History` 数组按时钟始终推进。单拍复位不会清空在途结果，冷启动时
还会有 STAGES 拍未知值。

从仓库根运行两种模式，观察 [unsigned.jsonl](unsigned.jsonl) 的第 2、4、6 行：
结果先清零，再连续两拍为未知。第 14 行复位没有丢掉第 10 行接收的
`255 × 255`，第 16 行仍交付 65025。

```sh
xumi project examples/stage59/xumi.toml --matrix --events
xumi project examples/stage59/xumi.toml --config signed --events --emit sv > Product.sv
```

需要查看每一级的实例时用[分层流水](../stage62mul)；
要核对实际硬乘法器与触发器数量，见[映射回放](../stage60)。
