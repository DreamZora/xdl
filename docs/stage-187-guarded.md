# 整字赋常量时，哪些位可直连？

在具名器件的物理映射中，可以直接写整字操作，无须为特定终值手算屏蔽常量：

```xumi
let increment = count +% 1
let tick = count == 5_999_999
next count = tick ? 0 : increment
```

当 `tick` 成立时，23 位的 `increment` 等于 6,000,000。位 7、8、10、11、15、16、17、19、20、22 为一，需要十个清零门。其余十三位已经是零；当 `tick` 不成立时，原表达式本来就选 `increment`。因此这十三位可在两种情况下都直接接和位。比较器能否用实际站点实现仍需单独检查。

## 从源码复跑

在仓库根运行下列命令；保留[原工程](../experiments/stage197/tdcarry/divider.xum)的分组比较，单独对照清零写法：

```sh
d=experiments/stage187/logic/scarce/feedback
out=$(mktemp -d)
sed '/let keep:/d; s/next count = increment & keep/next count = tick ? 0 : increment/' \
  experiments/stage197/tdcarry/divider.xum > "$out/divider.xum"
xumi implement "$out/divider.xum" --device-data "$d" \
  --pins "$d/pins.json" --seed 1 --out "$out/whole"
od -An -tx1 "$out/whole/image.bit"
```

默认 `KEY=3` 预期为 `08 00`。此[合成器件](../experiments/stage187/logic/scarce/feedback/README.md)只存一张表，镜像相同还不足以说明清零正确。[回归](../tests/fabric_guarded_selection.rs)按站点与引脚核对六段加法、23 条反馈、时钟、复位和灯的全部接线，改动加数或比较来源必须拒绝。另一组[载荷测试](../tests/fabric_guarded_words.rs)逐份读取实际逻辑表验证切片、同宽异源以及第 129 位的例外值。运行方法和原故障见[预登记](../experiments/stage187/logic/guarded.md)。

## 为什么正确的连接有时还要多留两个门？

在上述命令中给 `implement` 增加 `-P KEY=0`，预期为 `01 00`。这时加法结果的位 10、11 都已经为零，从逻辑上只需八个清零门。但两根和线均不能直接接寄存器，必须再经过两个原有的门。`KEY=1` 和 `2` 只需要各多留一个门，预期为 `02 00` 和 `04 00`。

当多输出单元能沿硬连线唯一对应站点时，映射器观察这些站点的实际输出脚与同型寄存器的输入脚。若没有相同导线，额外尝试一次 `guarded-access-` 候选，只撤回相应的旁路。开关也可能接通该路径，因此原样和完全旁路两种候选都继续参与布线。

## 为什么只增加物理候选？

- 仅在选择常量的条件下推导事实。真与、假或、反相、相等或不等的确定方向，可约束同一输入或有复位寄存器的相应位。跨多时钟域、未知来源及相互矛盾的条件不据此消去门。
- 另一支复用实际位宽的位运算与进位分解。只要无法证明某一位必定与常量相等，就保留该位选择门。分析有独立的工作预算，不按主机字长裁切。
- schema 2 保留原候选，另试 `guarded-` 接线，仍要通过完整的布局、布线与约束检查。能证明某位可直连不等于器件上有该通路。schema 1 与语言 IR 不变。
- 这是物理二态等价。未知选择会影响四态仿真的分支合并，不能用这里的结论改写解释、验证或导出的 RTL。
