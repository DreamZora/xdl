# 在 HX8K 上核对表内寄存和进位

在仓库根目录指定实验数据包 `icestorm-20250207-lc-1` 的目录为 `HX8K`，使用本次构建：

```sh
dir=experiments/stage187/ice
"$x" implement "$dir/flags.xum" --timing "$dir/board.xumt" \
    --pins "$dir/pins.json" --device-data "$HX8K" --seed 1 --out flags-build
```

- 写普通寄存器和 `+&`。若逻辑结果只送到一个正沿寄存器，`registered_table` 可以把真值和寄存器放进同一位置。
  时钟仍是 `CLK`，输出仅为 `Q`；不能用它替代需要沿前观察的组合信号。
- 示例把两个两位数的最低位放在 `x[0]`、`x[1]`，高位放在 `x[2]`、`x[3]`。
  `x=7` 时是 3 加 1，`overflow` 立即为 1，下一上升沿 `q` 变为 14。
- 查 `report.json` 的 `mapping` 和 `resources`。本例预期四个 `registered_table` 与一个固定方程；
  方程占两级进位和一个导出位置，不能把一个单元当作一处物理占用。
  实际位置由 `layout.json` 的站点索引对应 `device.json` 中的 `resources`，按物理编号去重。
  本包没有完整时序模型，数字回放和时序达标分开判断。引脚只供无板卡核验。
