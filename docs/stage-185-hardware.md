# 第 185 阶段：从交付字节看换档改变了什么

把同一个组合结果送到两个输出，换档可改变用一个还是两个 LUT。第二个例子只用一个 LUT，换档则改变位置和使用的连线。这两组[预登记](../experiments/stage185/hardware/README.md)分别检验网表和布局，所有数字均为人工构造的单角模型预期。

## 复制一份逻辑是否值得

从仓库根使用带九档实现的 `xumi`。下面每个输出目录都须是新目录。

```sh
d=experiments/stage185/hardware/fanout
for opt in balanced-1 balanced-2; do
    xumi implement "$d/fanout.xum" --device-data "$d" --pins "$d/pins.json" \
        --opt "$opt" --seed 1 --out "target/fanout-$opt"
    od -An -tx1 "target/fanout-$opt/image.bit"
done
```

[电路](../experiments/stage185/hardware/fanout/fanout.xum)要求 q、r 只在 a=1、b=0 时为真。[器件](../experiments/stage185/hardware/fanout/device.toml)用三个字节依次配置中央、西侧、东侧；每个字节高四位是真值，低四位分别控制 a、b 输入和 q、r 输出。先看 `image.bit`，再对照 `circuit.json` 和 `layout.json`：

- `balanced-1` 应为 **4f 00 00**。中央 LUT 同时接通 q 和 r。资源占用 40/100，最长路径 800 ps，在 1000 ps 周期内余 200 ps。总和代价 1.20，小于两侧方案的 1.25。
- `balanced-2` 应为 **00 4e 4d**。西、东两个 LUT 分别接通 q、r。占用多 20 份，最差建立裕量多 150 ps。平方和代价从 0.80 降到 0.7825。两个输出仍是组合逻辑，不可多一拍。

## 一个 LUT 的九种位置

```sh
d=experiments/stage185/hardware/lanes
xumi implement "$d/lanes.xum" --device-data "$d" --pins "$d/pins.json" \
    --seed 1 --opt area-2 --out target/lanes-area-2
od -An -tx1 target/lanes-area-2/image.bit
```

[九站器件](../experiments/stage185/hardware/lanes/device.toml)的 `area-2` 应选第 8 号站（从 0 起），只在末字节出现 `6e`。站点占 10 份，输出开关再占 7 份；不能从 LUT 个数推出这一差别。a 经焊盘、输入开关、表、输出开关、焊盘到 q 共 20 + 25 + 35 + 780 + 20 = 880 ps，b 到 q 为 878 ps。建立由 a 限制，保持两路均有 35 ps。

在 `report.json` 中按 `optimization.winner` 与 `runner_up` 找到两条候选。首选 `4A+T=1.56`，次选占 20 份、最长路径 790 ps，代价 1.59。只占 15 份的另一候选也得 1.59，但最差一项更高，不能挤掉次选。换用[清单](../experiments/stage185/hardware/lanes/xumi.toml)时根配置选择 `area-2`，`--config fast` 选择 `timing-3`；显式覆盖后查 `optimization.source`，带锁时不能绕过已锁档位。

[独立复跑](../experiments/stage185/hardware/README.md#复跑)还要核对所有档位的收紧预算、唯一解、全违例、缺模型、换档撤回和错锁。这里的 I/O 时钟只提供共同参考；真实器件、多时钟、独立保留题及厂商性能按[路线图](roadmap.md#第一批并行交付)另验。
