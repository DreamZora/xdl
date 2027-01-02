# 给同一个设计换器件

器件目录中只放一套描述：新格式用 `device.toml`（schema 2），[旧包](implement.md)用 `device.json` 加 `switches.bin`。板级约束另存 `pins.json`，必须匹配器件的 `part` 和 `package`。新格式把开关写在同一份 TOML 里，工程锁定的是原文件。

从仓库根试用[具名器件](../../../../experiments/stage184/description/device.toml)，`x` 为使用的程序，输出用新目录：

```sh
d=experiments/stage184/description
"$x" device check "$d"
"$x" device compile "$d" --out named-part
"$x" implement "$d/examples/demo.xum" --device-data "$d" --pins "$d/examples/pins.json" --out named-xor
```

只检查描述用 `device check`。紧凑包按块读取，仍核对完整性、每个站点和全部开关记录，返回的开关数包含同端点的平行边。即使记录跨块也不需要拆分文件。若报 `integrity mismatch`，先核对两个文件是否同一版。检查通过只说明该包可读且符合声明规则；能否放置、布线或满足时序需用实际设计核对。

生产镜像可以直接读原目录。例中 `image.bit` 应只有 `6e` 一字节，异或改为与应得到 `1e`。引脚次序另用 `a & !b` 检查，应得到 `4e`；仅将表的 `address` 反序应得到 `2e`。

- 定义模式时用 `role` 指定行为。站点 `pins` 以物理脚名引用导体。不要从模式名、脚名或坐标推断功能、连线或时序。
- `inputs` 和表的 `address` 各自低位在前。`base` 加表内偏移得到物理位址；站点和开关的 `writes` 则用绝对位址。表的每一行要有独立映射。
- 报 `aliased parameter offset` 或 `aliased tree offset` 时先修表内重复。例中 `offsets=[0,2,2,3]` 会让物理行 1、2 同指位 2；按 `physical row` 查表的 `address`，不是按逻辑脚顺序。恢复 `[0,2,1,3]` 再跑 `device check`。其他站点同位不一定有错，只有同时生效的反向写入才冲突。
- 先按诊断定位 `device.toml` 中的名字或行，再对照 `report.json` 的 `device_bindings`、`layout.json` 和实际镜像。错封装要改板级绑定，缺少物理弧要补器件数据。不要用空延迟当作零延迟。

[表树](../../../../experiments/stage187/structures/tree/device.toml)用 `role="table_tree"`。每个输入只进一个叶表，根表 `address` 列出叶名。检查各表独立的行序，不能按整张大表计位。

[进位链](../../../../docs/stage-187-adder.md)用 `role="adder"`。每段的 `a`、`sum` 和可选 `b` 低位在前且等宽。省略 `b` 表示零，用 `initial=true` 做加一。后续段把 `initial` 换成 `carry_in="j"` 并实际接通前一段的 `carry_out`。为 `+&` 留出末段进位及其走线。

若第一段只有 `carry_in`，也可用[低位分支](logic-mapping.md#加一的两个入口)做加一。最低位原信号接首段进位脚，另一路接反相逻辑。首段处理的是从第 1 位开始的高位，不能再把最低位算进段宽。

[表内寄存](../../../../experiments/stage187/structures/sampled/device.toml)用 `role="registered_table"`。沿用 `logic` 的局部图，另给 `clock` 和 `edge`。普通 `register` 与表内寄存均可声明 `edge="rising"` 或 `edge="falling"`，只能在对应沿采样。若同时需要组合结果，须另有组合出口。即使器件没有独立的表和触发器，也能从仓库根运行：

```sh
d=experiments/stage187/structures/sampled
"$x" implement "$d/demo.xum" --device-data "$d" --pins "$d/pins.json" --out sampled
```

预期 `image.bit` 为 `ac 81`。按[物理接线](../../../../experiments/stage187/structures/README.md)核对 8 行输入，检查时钟开关和高电平保持。

要比较[同分布线的局部压力](profile.md)，在 `[channels.upper]` 中写 `region="north"`、`capacity=3` 和 `wires=["n","stub","n_spare"]`。区域和导体须在根表中声明，容量等于该通道内不同导体的数量。按[双通道示例](../../../../experiments/stage185/channels/README.md)运行 `--opt balanced-2`，应选局部峰值为 1/2 的南路，镜像为 `0c`。局部压力不代替 `pools` 的容量检查。

同一种局部接线重复出现时用 [`tile_types` 和 `tiles`](../../../../docs/stage-184-description.md#复用整块接线)。逐个绑定全局导线，`base` 平移局部写位；不要在每个实例重复写表和开关。

```sh
d=experiments/stage184/tiles
"$x" device inspect "$d" --site east.cell --switch east.exit
"$x" implement "$d/twins.xum" --device-data "$d" --pins "$d/pins.json" --out twins
```

样例镜像应为 `6f 1f`，东侧出口写第 14 位。调换基址后应为 `1f 6f`。更多写法见[器件描述](../../../../docs/stage-184-description.md)。

同一互斥资源、同一组导线有不同功能时，给各站点写出互斥的选择位，例如一处要求 `{bit=7,value=true}`，另一处要求 `{bit=7,value=false}`。仅换站名、改表格内容或省略默认值，不能证明模式可区分。报 `multiple energized paths` 时核查默认导通和共用写位；同一信号分叉可以共享干线，但两条同时导通的路径再次汇到一根线上不能按单一路径核算时序。
