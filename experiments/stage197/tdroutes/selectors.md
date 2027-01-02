# 不再让两段线总是一起出现

2027-01-02 UTC · 起点 `944fff30`。37 条内部有向边的 64 种合法组合都能由同一组选择位解释，但[换位后](transfer.md)仍有 20 位各对应两个目的节点。检验连接之间是否仅仅碰巧共同出现。上游风险沿用[重复 PIP、站内直通和跨网误驱动](../../../docs/studies/pir-regressions.md)，保留此前未查明的路径和从未出现的选源状态。

1. 只取原 20 份校准和 18 对严格通过的位置对照。按原有向资源图寻找旧导体之间存在且仅有一条的后继，另要求上一条物理线在同一个目标坐标有唯一的已知出口拼写。不能用方向和距离推测另一中点。初查共 8 处候选，缺出口拼写的 1 处不使用。另 7 处和原导体一起可以构成 118 个只用一条新边的无争用组合、74 个同时用两条新边的组合和 16 个用三条的组合。
2. 按确定次序，每个新跳转用首个可行的四线组合做校准，最后一个作复核。不要选择最有利的原件。查每根导线、同线唯一来源和实交 PNL。按[同路的独立编码](README.md#仅复核传输不冒充-drc)只读普通未压缩结果，保留错网、重复、错误 CRC、撤回与现有未核实状态。没有额外的 DRC、时序、上板结论。不得把未报错等同于恢复成功。
3. 对每个候选只用已见的选源排除原解释。若同一目标的当前来源未见过，只能在校准题记录候选值供新题检验。旧目标都被否决、仍有不同解释、出现旧 59 位之外的写入均单独记录。未归属不能由多数票决定。
4. 将第一组选源得到的模型交给原生 Xumi，图中只含登记过的跳转，不提供复核答案。另有 16 种三跳转输入作不重叠的组合验收。每份输出对照相同路径的 TD 传输，交付和读回分别验证有效输入、实际占用、真值和 1,259 个主帧的全部位变化，遗漏一位、换错一条驱动必须逐一拒绝。未测位置初值仍未知。

## 复核组入场前的结果

`16d27dfc` 固定了 31 条对照输入。在[原先的 18 对检查](transfer.md)基础上，以 7 个校准报文匹配到 9 个新增位。原 59 位从 20 个多解位减到 8 个；新增 9 位在给定的目标线中各只有一个候选。这些数字都只是单目的线假设下的相容数，不是已知开关总数。另把 31 种指定拓扑逐一交给 Xumi `0869eb99` 并保留交付结果，未将后续 TD 验收输入挂给原生实现。

## 离线复跑

复用[已知路径](README.md#复跑投影和同路径对照)与[异地互补表](transfer.md#严格检查和复跑)的三个位置组、原始输入、`moves` 和 Bash 数组 `td`。本组使用 [`0869eb99`](https://github.com/DreamZora/xumi/actions/runs/53236032305) 对应的 `pir-linux-x86_64`，放在 `BRIDGE_KIT`。所有路径均指向私有隔离目录，尤其不能将来源或派生表交给公开 CI。

```bash
probe=(python3 -B -m experiments.stage197.tdroutes.probes --first "$FIRST" --second "$SECOND"
    --graph "$GRAPH" --package "$PACKAGE" --planes "$PLANES"
    --train "$PRIVATE/train" --held "$PRIVATE/held")
encode=(python3 -B -m experiments.stage197.tdroutes.reencode "${td[@]}" --mode encode)
"${probe[@]}" --out "$PRIVATE/extra"
"${encode[@]}" --inputs "$PRIVATE/extra/inputs/calibrate" --out "$PRIVATE/cal"
conditions=(--calibration "$PRIVATE/cal" --samples "$PRIVATE/extra/inputs"
    --relocate "$TRAIN" "$TEST" "$BOUNDARIES" "$PRIVATE/moves")
"${probe[@]}" "${conditions[@]}" --kit "$BRIDGE_KIT" --out "$PRIVATE/candidate"
"${encode[@]}" --inputs "$PRIVATE/extra/inputs/evaluate" --out "$PRIVATE/observed"
"${probe[@]}" "${conditions[@]}" --results "$PRIVATE/candidate" "$PRIVATE/observed" --out "$PRIVATE/compare"
```

看 `compare/report.json`。核对所有主帧差分和变化位的绝对值。原生端按所保留的候选对每条实际走线限制可用连接，不是让 Xumi 复现 TD 的默认策略；配置位仍由通用求解器按所选连接写入，没有用 TD 产物填充外围。
