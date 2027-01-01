# 停钟复位的两字节检查

从仓库根运行。只需本次构建的 `xumi`，输出目录须不存在。

```sh
d=experiments/stage190/reset
xumi device check "$d"
xumi implement "$d/toggle.xum" --device-data "$d" --pins "$d/pins.json" --out reset-map
```

[电路](toggle.xum)在 `en=1` 时翻转，`en=0` 时保持。按下低有效复位键，即使停钟也必须清零。松开后前两个上升沿仍保持 0，第三个上升沿才允许翻转。

[器件](device.toml)包含两级可交换的释放寄存器、一个二输入表和一位可选复位的反馈寄存器。没有时序数据。读 `reset-map/image.bit` 的两个字节，按[事先登记的位表](oracle.md#判对错)检查接线。原稿为 `e5 56` 或 `da 56`；仅把寄存器复位值改为 1，第二字节应为 `76`。若把首字节的第 4、5 位互换，释放会提早一拍。

Actions 中执行 `cargo test --locked --test fabric_async_reset`。[测试](../../../tests/fabric_async_reset.rs)由字节回放、改值再撤回，并检查声明缺项、错误极性、停钟再按键、跨域释放和 [YADAN 全尺寸输入](../../stage194/eg4/README.md)。YADAN 仅消费此处的单元种类，按映射电路校验，不把这个四脚器件当作 EG4。
