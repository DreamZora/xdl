# 采样帧：存一个读数，还是存整帧？

默认用 [compact](typed/pick.xum)：接收时就选定读数，只缓存数值和命中位。若采样前的选择路径太长，可改用 [buffered](buffered/pick.xum)，在寄存器后解码。两者共用[类型化接口](typed/readout.xum)、[泛型槽](slot.xum)和[九拍预期](short.jsonl)，仅替换选择器。

从仓库根执行，首条命令一次检查两种结构；第二条导出先存后选的硬件。

```sh
x=target/release/xumi
d=examples/sampling
"$x" project "$d/xumi.toml" --matrix
"$x" project "$d/xumi.toml" --config buffered --emit sv > target/readout.sv
"$x" diff "$d/typed/readout.xum" "$d/typed/readout.xum" --lib "$d/slot.xum" \
    --old --lib "$d/buffered/pick.xum" --new --lib "$d/typed/pick.xum"
```

- 默认每帧为 2 行、3 列的四位补码。低位起的第一格是 `[0][0]`，行列共用一个 `Cursor` 引脚，列号占低两位。帧形状与元素类型由 [`connect` 检查](typed/README.md)。
- 最早在接收后的下一拍交付；下游停顿时保持结果，同步高复位取消在途项。动态越界仍交付一笔，第 7 拍选择列 3 时 `reply_hit=0`，不会读到下一行。
- `diff` 显示默认配置从 28 位状态减至 6 位：一端保存 24 位帧、3 位坐标和 1 位有效标记，另一端保存 4 位读数、1 位命中和 1 位有效标记。

## 同一批输入的综合结果

[独立预期](../../experiments/engineering/sampling.py)按行列坐标和单槽交付规则计算。每档 257 拍，对照解释器、静态 ORC 和四种输出综合前后。下表为 [SV 通用综合](../../experiments/engineering/sampling.json)，顺序为先存再选 → 先选再存。

| 行×列×位宽 | 触发器位 | 组合单元 | 最长组合级数 |
| --- | ---: | ---: | ---: |
| 1×1×1 | 4 → 3 | 11 → 9 | 3 → 3 |
| 2×3×4 | 28 → 6 | 56 → 33 | 3 → 4 |
| 3×5×7 | 111 → 9 | 266 → 163 | 5 → 6 |

后两档省下的状态以增加一级组合逻辑为代价。具体频率还要看器件布线。若后续要换坐标重读同一帧，这两种结构就不再等价。
