# 段间进位和最终进位不是同一条线

[第 187 阶段公开判据](../adder.md) · 合成架构，基线 `f10cfaec`。5 位加法分为低 2 位和高 3 位。两段的和直接到 Q0…Q4；低段进位必须经 `link` 到高段。只有高段带进位出口且 `exit` 导通，Q5 才能取到最终进位。

| 源码 | 引脚 | 预期镜像（十六进制） | 独立预期 |
| --- | --- | --- | --- |
| [full_sum.xum](full_sum.xum) | [pins.json](pins.json) | `77` | 1,024 组，完整的 A + B |
| [wrapped.xum](wrapped.xum) | [wrapped.json](wrapped.json) | `27` | 1,024 组，取 A + B 的低 5 位 |
| [increment.xum](increment.xum) | [increment.json](increment.json) | `7b` | 32 组，完整的 A + 1 |

[器件](device.toml)只传一个字节。位 0、1 分别使能低、高段；位 2 选用 B 输入，两段须一致；位 3 是初始进位；位 4 打开末段的进位出口。位 5、6 分别导通 `link` 和 `exit`，位 7 保留为零。禁用 `exit` 时，`+%` 仍应交付，`+&` 必须失败。把低段的初始进位写错为 1，交付仍能成功，[镜像回放](check.py)须在 A = B = 0 时发现 1 ≠ 0。

在仓库根用单个 Xumi 检查原包并从编制包交付：

```sh
d=experiments/stage187/adder
out=$(mktemp -d)
xumi device check "$d"
xumi device compile "$d" --out "$out/pack"
xumi implement "$d/full_sum.xum" --device-data "$out/pack" --pins "$d/pins.json" \
    --seed 1 --out "$out/sum"
od -An -tx1 "$out/sum/image.bit"
```

[双套隔离验收](../../through197/kits/README.md)选 `validation=physical-kits`，看 `physical/features/adders.json` 中两套程序的镜像、向量数与首错。[Rust 回归](../../../tests/fabric_adder.rs)另按实际引脚核对两操作数互换、争用、改线和撤回，并把 129 位加一落到 64 + 65 位两段，逐位回放 0…129 个连续低位为 1 的输入。
