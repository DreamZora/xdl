# 一次换脚是否改对了整组配置？

在 [schema 2 器件描述](../../../../docs/stage-184-description.md)中，按站点指定触发条件。例中选到 `first` 就要清掉未用站点 `idle_A` 的第 7 位，并置位第 8 位。未选中时不写这三位，保留其他合法写入或默认值。

```toml
[[groups]]
name = "A"
triggers = ["first"]
members = [
    {site="first", bit=3219, value=true},
    {site="idle_A", bit=7, value=false},
    {site="idle_A", bit=8, value=true},
]
```

用 `xumi device check DIR` 先查成员、位址、字段宽度和覆盖。条件帧或裁零可能省略配置字节时，用器件根字段 `zero_reset` 给出硬件复位清零的依据。帧内 `reset=true` 只重置流校验。不要用条件帧代替组级要求。

按[完整示例](../../../../experiments/stage191/device.toml)在 `[recipe.frames.bank]` 给出帧长、字长、字节顺序、区末填充和地址序列。每条 `records` 的 `source` 是起始**位**址，连续取数时跳过 `ecc` 自动生成的校验字段。示例每帧 101 个 32 位字，扣除 13 位后取 3,219 个配置位。条件、裁零和普通帧的 `source=[起始位,字节数]` 不与 `bank` 混用。

从仓库根执行：

```sh
d=experiments/stage191
xumi implement "$d/timed.xum" --pins "$d/pins.json" --device-data "$d" --out frames
```

`frames/image.bit` 应为 2,847 字节。首帧字 50 为 `0x0320`，第二帧全零但必须存在。用引脚表副本把 `a` 从 1 改为 4，换新输出目录；第三帧字 0 应由 `0x376` 变为 `0x0f6`，四种输入仍输出异或。按[帧次序和解码方法](../../../../docs/stage-191.md)核对实际字节，别把测试用引脚当实板约束。
