# 给三个寄存器双写，给 3×4 图像修点

[寄存器组](typed/bank.xum)每项是 `Slot { locked: bit, word: uint[W] }`，默认一个字占四位。索引 0 在最低位。[组合写逻辑](typed/patch.xum)只知道元素类型 `T`。两次更新先 A 后 B，同址时 B 赢；地址 3 对本次写无效，不取消另一次写。上升沿同步高复位清空三个字，否则由唯一的 `next slots` 同时提交。例中第 2 拍的沿后读取已可见 B 的值；地址 3 读零。

从仓库根运行，只需本次构建的 `xumi`：

```sh
d=experiments/stage130/public/typed
target/release/xumi "$d/bank.xum" --lib "$d/patch.xum" --sim - <<'JSON'
{"inputs":{"rst":1,"ai":0,"a":3,"bi":0,"b":9,"rd":0},"expect":{"locked":0,"value":0,"snapshot":0}}
{"inputs":{"rst":0,"ai":0,"a":3,"bi":0,"b":9,"rd":0},"expect":{"locked":1,"value":1,"snapshot":9}}
{"inputs":{"rst":0,"ai":3,"a":0,"bi":2,"b":5,"rd":3},"expect":{"locked":0,"value":0,"snapshot":1289}}
JSON
```

[图像窗口](typed/window.xum)按行从左到右构造十二个 `Pixel`，用 `repair` 替换坐标 (1,2)。三个输出分别是换轴后的 4×3 图像、从 (1,1) 开始的 2×3 窗口、首行从列 1 开始的三个像素。以下例子中修复值 4 在 `columns` 的第 7 项，在 `crop` 的第 1 项，下标从 0 起。

```sh
target/release/xumi experiments/stage130/public/typed/window.xum --sim - <<'JSON'
{"inputs":{"first":1,"middle":2,"last":3,"repair":4},"expect":{"columns":1073742625,"crop":64,"stripe":0}}
JSON
```

## 试一次真实改动

给 `Slot` 末尾新增一位 `parity`，由调用者提供，随整字保存。原 `locked`、`value` 输出仍须取原字段，`snapshot` 新增三位。

- [位串版](plain/bank.xum)只改记录会在传入 [patch](plain/patch.xum) 时报 `E_TYPE`。两文件同时加宽数组与写口仍不够：漏改两处读偏移，第 2 拍 `value` 应为 1，实际为 2。
- 具名版只改 `bank.xum` 的一处字段声明。两版都重新展开父模块和一个写逻辑实例；新写法减少的是同步维护的规则，不是硬件位数或重建范围。
- 另验六项错误编辑的冷、热首差及撤销。静态越界、位串冒充记录、输出形状不符由编译器拒绝。互换两次写的优先级，第 2 拍 `value` 应为 2，实际为 1；交换首行前两个同型像素，第 1 组输入 `columns` 应为 1，实际为 4096。后两项需要独立的行为预期。

## 复核硬件

[宿主检查程序](__main__.py)需要 Python 3.11+、Icarus 12.0 和带 iCE40 库的 Yosys 0.52。同一候选 `e145066f` 分别编译显式与具名写法。在仓库根运行：

```sh
python3 -m experiments.stage130.public target/release/xumi
```

每种写法共 489 组、753 个观察时刻。寄存器用列表模型更新三个字，穷举读、双写地址组合，检查沿前和沿后；图像逐位点亮所有输入，以坐标重建输出，含被替换而不应出现的旧位。分别检查冷、热解释结果、端口顺序和位宽、双 RTL 和两级 RTLIL 在通用综合前后的回放。下表为两版四格式一致的 Yosys `synth -flatten -noabc` 结果。选择器包含在组合单元内，按选择端是否直接连到 `rd` 分列。

| 电路 | W | FF | 组合单元 | 逻辑级 | 读选择 / 其余选择 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 寄存器组 | 1 | 6 | 31 | 4 | 6 / 6 |
| 寄存器组 | 3 | 12 | 43 | 4 | 12 / 12 |
| 新增 parity | 3 | 15 | 46 | 4 | 12 / 15 |
| 寄存器组 | 43 | 132 | 283 | 4 | 132 / 132 |
| 图像窗口 | 1、3、10 | 0 | 0 | 0 | 0 / 0 |

默认寄存器组除读数与双写优先级的选择器外还有 19 个组合单元，用于地址译码和写使能。单独将 SV 用 `synth_ice40` 映射：默认寄存器组两版均为 26 个 LUT4、12 个 FF；[位串窗口](plain/window.xum)和具名窗口都只有接线。两工程都没有块 RAM。另用[显式同步 RAM](../../../examples/storage/ram.xum) 作结构对照，`D=256,W=16` 映射出 1 个 `SB_RAM40_4K`。这里核对的是映射资源，不是布线时序。

未知控制另计：[组合包装](overlay.xum)使用同一个 `patch[T = Slot]`，对三组数据分别穷举两地址各位的 0、1、X，共 243 组，其中 195 组含 X。逐一补全所有二态地址，只有所有结果一致的位才保留。解释器通过[未复位探针](probe.xum)注入 X；硬件直接驱动组合包装的引脚。解释和四格式综合前后均逐位一致，未将组合控制的结果外推到触发器的未知使能。
