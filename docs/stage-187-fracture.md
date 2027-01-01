# 第 187 阶段：同一位置的两个出口

[公开器件](../experiments/stage187/fracture/part/device.toml)用一个 64 位配置区实现两种组合。
一个出口只能读低 32 行；另一个出口可以读整个区，或由另五个输入索引高 32 行。
两种组合的实际地址、共用导线和出口都有明确声明，不从坐标或模式名推断。

| 两个输出 | 何时可共存 |
| --- | --- |
| [六输入异或与五输入异或](../experiments/stage187/fracture/shared.xum) | 两张表的低 32 行逐位相同。只改小表第 0 行就产生相反写入。读口的物理引脚顺序不同，要按各自的地址顺序比较 |
| [五输入异或与五输入与](../experiments/stage187/fracture/split.xum) | 两口独立使用低、高 32 行，各有三个私有输入，另两个接在相同导线上。共用信号从两个降到一个时，九条不同的网不能接到八根线上 |

每个输出对应一个 `logic` 站点。第一种组合用相同 `base`，第二种用不同 `base`；
右侧两种接法都独占 `port_q`，不能同时使用。左侧还需要自己的出口 `port_p` 和可达的引脚。
两个共用输入中，一个直连，另一个由实际开关从 b、i 选取。单纯给两个模式相同的坐标不建立任何共享关系。
这些是 [LUT6_2 和 ALM 的公开约束](studies/fabric-vendors.md#两个函数能否共用一个位置)
的压力例，不是两家器件的位流。

## 绑定不同脚序，再核对配置和时序

[配对搜索](../src/fabric/pir/selection/fracture.rs)在已有候选之后尝试：
先固定直接驱动导线的板级信号，把两口都需要的网放入共用输入，再填各自的私有脚。
变更引脚时按新的每一行重建原来的输入地址。只看两张表的输入数会漏掉信号身份，只交换导线会改变函数。
同一入口供[全量选择](../src/fabric/pir/selection.rs)和[检查点恢复](../src/fabric/pir/incremental.rs)使用。
候选仍须通过实际站点、布线、配置位和时序核对。边界是每次配对两张表，
最多试 16,384 对、追加 8 个方案，总复制量按单元加参数项限 4,194,304；
保留原候选，不以搜索停止宣告硬件无解。

## 从 9 字节读回两个函数

在仓库根设置 `x` 为本次构建的可执行文件，输出目录须尚不存在。

```sh
d=experiments/stage187/fracture
"$x" implement "$d/shared.xum" --device-data "$d/part" --pins "$d/pins.json" --opt area-3 --out target/shared-pair
"$x" implement "$d/split.xum"  --device-data "$d/part" --pins "$d/pins.json" --opt timing-3 --out target/split-pair
```

前八字节为表，第 0 行在第一个字节最高位。第九字节由高到低是两路出口使能、
共享输入选择、分裂选择和四个零位。因此原引脚的两例末字节应分别为 `c0` 和 `d0`；
分裂例两边一起换成 i 应为 `f0`。只核对最后一字节不能发现表内容错误。
[独立回读测试](../tests/fabric_fracture.rs)直接按上述位序和外部输入求值，
按[预登记](../experiments/stage187/fracture/README.md)核对九档、配置冲突、换脚、撤回与出口故障。
