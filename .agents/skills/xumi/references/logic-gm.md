# 检查 GateMate 是否用了一棵表树

在仓库根运行，`x` 指向本次构建，`DATA_ROOT` 下有[原包](gatemate.md)
和试用包 `ccgm1a1-fbga324-tree`。两份器件数据均只含 `device.json`、`switches.bin`。
下面的引脚用于数字核验，不是板级接线建议。

```sh
demo=experiments/stage187/gm
out=$(mktemp -d)
for part in ccgm1a1-fbga324 ccgm1a1-fbga324-tree; do
    "$x" implement "$demo/tree_gate.toml" --device-data "$DATA_ROOT/$part" \
        --pins "$demo/pins.json" --seed 1 --out "$out/$part"
done
```

- `sample` 是无复位的具名时钟域，数据输入和输出都要写 `@sample`。首次上升沿前没有已知值。
- 观察 `report.json` 的 `resources`。同一条 `(a & c) ^ (b | d)` 在旧包用三个 `lut`，
  树形选择应为一个 `table_tree:2,2`，两者都只过一个 `dff`。
- 从 `circuit.json` 查实际分组：`I0,I1` 和 `I2,I3` 各进一张二输入表，
  两个结果再进根表。参数按这三张表顺序各四行，地址低位在前。
  四输入函数未必可以这样分组；仍用普通表达式，不手写器件原语。
- 要核验实际位置，另在准备好独立工具的宿主执行
  `python3 -B -m experiments.stage187.gm.check "$x" "$DATA_ROOT" "$out/replay"`。
  在 `replay/summary.json` 的 `seeds` 下分别查 1、7、41 的 `cases.baseline.locations` 与
  `cases.tree.locations`：包含寄存器和引脚桥接，预期从五个位置减为三个。
  不以逻辑单元计数推断布线、时序或实板结果。
