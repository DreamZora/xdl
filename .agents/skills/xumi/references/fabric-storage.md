# 用存储合同选择物理 RAM

先看 [Xumi 的端口规则](../../../../docs/storage.md#ram-端口与冲突)。
对同钟同步存储，用 `read_old` 取写入前的字，`read_new` 取按掩码合并后的字。
`we=1` 且掩码全零仍不改存储；`re=0` 时读口保持。不要为了放进某种硬块改变同址行为。

在仓库根运行，`x` 是使用的程序，交付目录须不存在：

```sh
d=experiments/stage190/storage
"$x" device check "$d"
"$x" implement "$d/examples/tensor.xum" --device-data "$d" \
  --image "DATA=$d/examples/weights.hex" --pins "$d/examples/pins.json" \
  --opt area-3 --out tensor-build
```

[电路](../../../../experiments/stage190/storage/examples/tensor.xum) 的每个 4 位有符号字分到两个
2 位银行。`image.bit` 应为 `95 3c 06`。改用 `timing-3` 和新目录，快速出口应给 `95 3c 0e`。
将 `read_old` 改为 `read_new` 后重做，检查同址写：原字 9、数据 6、掩码 A 的读值应由 9 变为 3，
两者下一次读都为 3。确认 `report.json` 的 `timing_analysis.scenarios` 包含读写两个时钟脚的检查。

编写[器件描述](../../../../docs/stage-190-storage.md)时，`role="memory"` 使用 `behavior`
指定同沿读旧、读新、反沿写或互斥单口。必须显式给出写使能极性、精确几何、初始位映射和各个物理脚。
反沿写模式检查事务捕获寄存器和高电平半周期预算。共享单口要求同址且能证明读写互斥。
缺初值、掩码、时序弧或配置映射时补齐原始数据，不把未核对项当作零。
