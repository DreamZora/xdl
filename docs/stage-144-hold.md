# 第 144 阶段：整批换牌和分路面板修改

**要把每个坐标都计算一遍，用 `array_collect`；只有一个动态地址要清除，保留 `array_set`。** [检票牌](../experiments/stage144hold/parallel/board.xum)共 N 项。整体镜像时读取沿前的状态，不会把左侧刚换好的牌拷回右侧。闸号、有效位和补码偏移始终属于同一张牌。

```xumi
for i in N {
    let prior[i] = mirror ? held[N - 1 - i] : held[i]
    let selected[i] = bit_at(load, i) ? incoming[i] : prior[i]
}
let planned = array_collect(Board, selected)
let issued = pause ? held : planned
let cleared = array_set(issued, slot, Ticket.zero)
next held = erase ? cleared : issued
```

## 第三轮：先更新所有坐标，再清一个地址

[预登记](../experiments/through156/README.md) `18f0c1b2`，[独立状态判据](../experiments/stage144hold/spec.md)及[故障](../experiments/stage144hold/oracle.py) `1f1adda8`。候选 `82bd2bf0` 冻结后才迁移和分派修改。对照[原写法](../experiments/stage144hold/original/board.xum)，新写法不维护初始副本、每轮下一个数组的下标或末项编号。两版修改 N 都只需改一个参数。改动不影响原有驱动、清除优先级和硬件状态路径。

旧程序 `3f2e46a8` 的原版用解释器与静态 ORC 实跑，`82bd2bf0` 的原版与新式用普通解释器实跑。每档 257 拍、513 个观察时刻。均核对 V1 常驻与新进程结果、参数切换和撤回，四种硬件输出分别在综合前后与独立预期一致。表中成本来自 Yosys 0.52 的 `synth -flatten -noabc`，两种写法的每项综合指标相同。节点数只比较冻结时的两份源码，不归因为后续 IR 优化。

| 项数 | 原式 → 新式 IR 节点 | 状态位 | 双 RTL、字级 RTLIL 的组合单元 | 门级 RTLIL 的组合单元 | 最长逻辑级数 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 39 → 36 | 8 | 33 | 33 | 4 |
| 5 | 136 → 117 | 40 | 205 | 204 | 5 |
| 9 | 228 → 193 | 72 | 373 | 373 | 5 |
| 17 | 412 → 345 | 136 | 719 | 707 | 6 |

5 槽中第 2 拍装满。第 3 拍屏蔽镜像或误判负号，分别在沿后读错 `display`（应为 569311141792，实为 689872211332）和 `last_late`（应为 1，实为 0）。第 4 拍暂停并清第 0 项，若暂停优先，最低字节会保留 160。第 5 拍清除覆盖同拍装入，第 6 拍地址 5 越界，不得误清。每个注错都从同一原版重新开始，核对正确前缀和撤销后的完整结果。

两版把清除项换成同宽同字段的 `Shadow.zero` 都在清除处报 `E_TYPE`。另在候选冻结后追加收集点反例：将所有 `selected[i]` 替换为 `Shadow.zero`，`array_collect` 在 `selected` 处指出第一个错误元素 `selected[0]`。这是补充诊断，不计入预登记故障数。

## 第四轮：给像素面板加独立冻结与翻转

[起点](../experiments/stage144hold/edit/panel.xum)每拍装载整条输入，第 3 拍沿后就与[公开判据](../experiments/stage144hold/edit/public.jsonl)不同：冻结时仍要清空被选中的像素，预期 321560448，实为 877560260。翻转只改变被写入像素的来源，保持项不能移动。

两次新会话分别只读起点、同一份[任务](../experiments/stage144hold/edit/task.md)、公开 8 拍及一份对应机制的提示，使用同一候选程序。先派发原式，再派发并行构造。每组限 15 分钟、最多两次公开修正；两份首稿均通过公开检查，冻结后再执行独立样本。检查器确认仅替换准许的绑定区，重放未保存修改与新进程结果一致。

| 首稿 | 机制提示 | 增 / 删行 | 读题至公开检查结束 | 修正 |
| --- | --- | ---: | ---: | ---: |
| [逐次更新](../experiments/stage144hold/answers/original/first.xdl) | [array_set](../experiments/stage144hold/answers/original/guide.md) | 6 / 1 | 11.55 秒 | 0 |
| [并行构造](../experiments/stage144hold/answers/parallel/first.xdl) | [array_collect](../experiments/stage144hold/answers/parallel/guide.md) | 6 / 3 | 15.03 秒 | 0 |

隐藏样本按 1、3、8 项分别重放 257 拍。所有输出在原生解释、四种硬件输出及各自综合后核对一致。两份首稿分别产生 6、18、48 位状态，组合单元 3、19、65，最长均为 2 级。每种写法只有一份独立作答、模型默认设置相同，具体模型修订及 token 未测，不作效率排名或真人推断。

[完整结果与命令](../experiments/stage144hold/README.md)。这两轮支持把按静态坐标一次构造作为可选写法；单址更新仍有独立用途，不能一律替换。
