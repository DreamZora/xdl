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

## 对比同一计数器的三份镜像

另备试用包 `ccgm1a1-fbga324-tree-sampled`。从仓库根运行，`x` 和 `DATA_ROOT` 同上。
三个目录的器件与封装相同，只额外开放组合树、表内寄存等选择。保留同一份同步复位和使能逻辑。

```sh
d=experiments/stage181
out=$(mktemp -d)
for part in ccgm1a1-fbga324 ccgm1a1-fbga324-tree ccgm1a1-fbga324-tree-sampled; do
    "$x" implement "$d/pulse_count.toml" --device-data "$DATA_ROOT/$part" \
        --pins "$d/native/pulse_count.pins.json" --seed 1 --out "$out/$part"
done
```

- 看 `report.json` 的 `resources`：最后一份应由四个 `registered_table` 保存四位状态。
  在 `circuit.json` 核对 I0 为同步复位，I1 为下一值，真值行 `[0,0,1,0]`，没有新增一拍。
- 三种子 1、7、41 的[独立镜像复核](../../../../docs/stage-197-trees.md)均为 29 → 17 → 14 个配置槽，
  各含四个输出桥。这是该工程的结果，不代表其他电路同样受益。
- 从 `timing_analysis.paths` 查 `same_clock`，并核对 `coverage`。此例的输入路径仍缺时延，
  外部输出也未约束，不能用已知最慢路径宣称时序签核或比厂家快。

## 同一包还要放掩码 RAM

用 `device check` 查 `revision`。树形包应为 `…-tree-2`，带表内寄存的包应为 `…-tree-sampled-2`。
旧树形包缺少存储写使能和掩码的极性，若出现 `no matching memory geometry`，先换新版数据，不要改写电路。

```sh
d=experiments/stage181
out=$(mktemp -d)
"$x" implement "$d/masked_bank.toml" --device-data "$DATA_ROOT/ccgm1a1-fbga324-tree-sampled" \
    --pins "$d/native/masked_bank.pins.json" --seed 1 --out "$out/bank"
```

在 `resources` 查一个 `ram_hold_2048x10:we-high:mask-high`，按实例核对 `delayed` 的十位状态和读有效位。
写入时保持读输出，复位禁止写入但不清空 RAM。按[存储验收](../../../../experiments/stage197/quality/ram.md)
从输出字节复核真实写沿；用解码后的坐标数占用槽，桥接的两个半块可能共用一槽。
