# 同样一拍，先保存整帧还是先取样？

一个接收端每次交来一帧有符号读数和一个行列坐标。选中值最早在接受后的下一拍交付。下游未就绪时保持结果，同步高复位取消在途项。动态越界仍产生一笔结果，`hit=0` 将它与真正的零读数分开。

[先选再存](compact/pick.xdl)只需保存一个读数和命中位。[先存再选](buffered/pick.xdl)保存整帧和坐标，输出侧再选择。两者共用[端口和连接](readout.xdl)与[泛型槽](slot.xdl)。默认配置是 2 行、3 列、每项 4 位：

```sh
xdl=target/release/xdl
d=examples/sampling
"$xdl" diff "$d/readout.xdl" "$d/readout.xdl" --lib "$d/slot.xdl" \
  --old --lib "$d/buffered/pick.xdl" --new --lib "$d/compact/pick.xdl"
```

两个版本的顶层文件相同，变化只在一个叶模块。输出含 `register_bits: 28 -> 6 (-22)`：旧槽保存 24 位读数、3 位坐标和 1 位有效标记，新槽保存 4 位读数、1 位命中和 1 位有效标记。这个差异不证明两者行为相同，用[同一份输入](short.jsonl)同时检查两种写法：

```sh
for mode in buffered compact; do
  "$xdl" "$d/readout.xdl" --lib "$d/slot.xdl" --lib "$d/$mode/pick.xdl" \
    --sim "$d/short.jsonl"
done
```

- `AXES` 按低位到高位列出列号和行号的宽度。这里列号占低两位，行号占一位。`$at`、`$offset` 和 `$sum` 在编译时得到切片边界。第一个坐标是 (0,0)，第一个字取帧的最低 4 位。
- `Grid` 保留行列形状和元素符号。`bank[row][col]` 是硬件选择，`in_bounds` 检查每一维。列号 3 不能读出下一行。
- `slot[T = Reading]` 与 `slot[T = Snapshot]` 都只移动整个载荷。通用槽无须声明任何字段。只有了解布局的调用方才能读坐标。
- `connect` 把帧与结果向前接，把就绪信号接回，时钟与复位仍显式连接。相同方向和宽度不能保证业务来源正确。

## 路径和面积如何变化

[可复跑对照](../../experiments/engineering/sampling.py)对两个版本分别运行解释器、静态 ORC 和四种输出的综合前后回放。每档同一批 257 拍，从逐项整数数组和单槽交付规则算预期。下表来自[SV 通用综合](../../experiments/engineering/sampling.json)，顺序为先存再选 → 先选再存。

| 行×列×位宽 | 触发器位 | 组合单元 | 最长组合级数 |
| --- | ---: | ---: | ---: |
| 1×1×1 | 4 → 3 | 11 → 9 | 3 → 3 |
| 2×3×4 | 28 → 6 | 56 → 33 | 3 → 4 |
| 3×5×7 | 111 → 9 | 266 → 163 | 5 → 6 |

当整帧只用来读一个坐标时，优先先选后存。后两档最长组合路径多一级，评估目标频率还要对具体器件布线。若后续需要换坐标重读同一帧，这两种实现就不再等价。
