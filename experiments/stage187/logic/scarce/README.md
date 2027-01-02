# 七个位置，一张可编程表

[原始失败和判据](../scarce.md) · [独立检查](../../../../tests/fabric_scarce.rs)。只取 23 位组合比较，去掉分频灯的寄存器、清零和进位。公开夹具用合成引脚、固定连线和两字节配置，不含实物配置数据。

在仓库根运行：

```sh
d=experiments/stage187/logic/scarce
out=$(mktemp -d)
for key in 3 0 2 1 4; do
    xumi implement "$d/compare.xum" -P KEY="$key" --device-data "$d" \
        --pins "$d/pins.json" --seed 1 --out "$out/$key"
    od -An -tx1 "$out/$key/image.bit"
done
```

预期依次为 `08 00`、`01 00`、`04 00`、`02 00`、`10 00`。`ten` 是唯一可编程位置，低位在前的四个输入接 count[10] 到 count[13]，只允许第 KEY 行为一。其他六个门保持不变，输出只应在 5,996,927 + 1,024 × KEY 为一。单独的比较器允许 KEY=4；[分频灯](../../../stage197/tdcarry/README.md)在这个值需要额外的计数清零接线，故其参数边界不同。

手动 Actions 选择 `validation=pir`，检查 `cargo test --locked --test fabric_scarce`。先把 `ten` 限制为固定判 3，再换回可编程表；检查每个逻辑脚的来源、所有行、23 种单比特偏差及恢复。删除唯一站点、错接中段输入或改变另一只固定门的真值都应使交付失败。另一例改接末端两脚，实现受使能控制的三位奇校验。四位函数虽能放进一张表，但使能脚到不了它；该表只应计算奇校验，两半均为 `96`，使能在固定与门接入。
