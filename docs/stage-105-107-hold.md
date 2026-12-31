# 第 105～107 阶段：排班台迁移和三对独立修改

**三种错误需要不同的检查。** 3×5 的座次表转置后仍然有 60 位，必须核对坐标与输出值。把同宽的两个岗位接反，需要写明预期来源。人员记录与班次枚举即使都是 4 位，也可在类型检查时拒绝混用。

[预登记](../experiments/iteration/README.md) `77f902d1` 先于布局 `8356f5be`、接线 `cbf13dcd` 和类型绑定器 `13857336` 的冻结。独立出题者在查阅这些实现前分别保存了[题面](../experiments/iteration/shape/sealed/tasks.md)和[独立预期](../experiments/iteration/shape/sealed/oracle.py)。布局候选提交时间比详细输入文件的保存时间早 16 秒；此前的登记仅覆盖场景和判据摘要。三项都在取得冻结修订后才接入。本轮使用开发基线 `b9e43c1a` 的默认 release 解释器和编译器。收卷后在 `7ce8f494` 公开材料。

## 第三轮：分别核对坐标、来源和载荷身份

每项都是组合电路，无额外状态。分别复核三个模块，未将它们串成一条端到端排班流水线。样本数按一份实现、一条路径计算。[原始结果](../experiments/iteration/shape/results.json)中的成本为 Yosys 0.52 `synth -flatten -noabc` 后的通用组合单元数 / 最长逻辑级数，不能推断器件频率。

| 交接环节 | 每份样本 | 结果 |
| --- | ---: | --- |
| [座次表](../experiments/iteration/shape/roster/seat.xum) | 512 | 对 15 个单热点和一份逐格编号的座次表各查 32 对行列，包括合法零、非法行和非法列。双 RTL 与字级 RTLIL 从[手写选择](../experiments/iteration/shape/roster/plain.xum)的 104/10 降至 90/5；门级为 101/10 → 90/5 |
| [岗位交接](../experiments/iteration/shape/roster/handoff.xum) | 512 | 穷举两个 4 位岗位码与替班位。原版和只重排具名实参的版本均通过两种检查，四种输出都是 8/1。输出同时观察当值和候班人员 |
| [值班牌](../experiments/iteration/shape/roster/badge.xum.in) | 每种载荷 512 | 两个 2 位字段的记录与 16 项枚举分别选择。核对输入、输出布局名和全部码字；同名显式模块与绑定后的模块在四种输出都是 4/1 |

- 在座次表输入插入转置后，`(0,1)` 仍合法，却从行优先的 2 变为 6。解释器第 2 组在 `person` 检出。单查 `hit` 检不出此错。
- 中间量 `primary`、`substitute` 交换来源时，检查[直接绑定](../experiments/iteration/shape/roster/direct.json)仍通过；[追查来源](../experiments/iteration/shape/roster/origin.json)沿 `handoff.route.current` 找到 `primary` 第 5 行，预期 `active`，实际为 `relief`。第 3 组 `now` 从 0 变为 1。这里验证的是 `origin`，不涉及 `links` 成组展开。
- 仅将绑定后班次模块的一个输入换成人员记录，在三元选择处报 `E_TYPE`。拒绝来自普通 Xumi 的具名布局检查，模板只负责给出完整的单一类型版本。

## 第四轮：首稿能否直接使用

六个不继承历史的独立会话，按仓位候选、仓位显式、过滤显式、过滤候选、称重候选、称重显式的顺序发题。每对只拿到对应[起点](../experiments/iteration/shape/starters/)、相同需求、一个算例及各自方法，使用默认模型设置。限时 15 分钟，限三稿，第一次公开检查成功即收卷。仓位和过滤公开检查生成 SV，称重检查接线。隐藏验证在收卷后单独运行。

| 任务 | 显式版 | 候选版 | 隐藏结果与硬件代价 |
| --- | --- | --- | --- |
| 105，货位从一组改两组 | [16.693 秒，+5/−3](../experiments/iteration/shape/answers/bins-old/bins.xdl) | [16.699 秒，+5/−5](../experiments/iteration/shape/answers/bins-new/bins.xdl) | 各 56 组。双 RTL、字级为 25/5 → 20/3，门级 24/5 → 20/3 |
| 106，称重修复去皮并增加旁路 | [14.808 秒，+4/−4](../experiments/iteration/shape/answers/scales-old/scales.xdl) | [14.750 秒，+4/−4](../experiments/iteration/shape/answers/scales-new/scales.xdl) | 各 128 组。两份源码相同，双 RTL、字级为 17/7，门级 14/6 |
| 107，记录与枚举两路增加拒绝条件 | [15.007 秒，+4/−4](../experiments/iteration/shape/answers/filters-old/) | [15.902 秒，+2/−2](../experiments/iteration/shape/answers/filters-new/filters.xdl.in) | 各两种载荷，每种 256 组，四种输出都是 5/3。显式版改两个文件，绑定版改一个模板 |

六份首稿均通过，未修订，未发现超出题面范围的源码修改。仓位候选首次编译提示两个 `mux` 配置超出声明的验证覆盖，并未拒绝合法组合。称重原始错接在直接检查下通过，在 `origin` 下被拒绝；两份作答都自行修正了错接，不能由此推断诊断使作答更快。模板减少了一次同步编辑，也增加了生成步骤。

[时间和首次诊断](../experiments/iteration/shape/collection/times.json)为发题前记录到留稿程序完成公开检查的墙钟时间，含发题和调度开销，不含隐藏验收。每种写法只有一份作答，模型修订、token 未测，不做效率排名。

## 从仓库根复测

需要 Python、Icarus 12.0、Yosys 0.52 和要核对的实际程序。原测用 `target/iteration-base`，复查其他构建时替换最后一条命令的程序路径：

```sh
cargo build --release --locked --bin xumi
python3 -B -m experiments.iteration.shape target/release/xumi --verify
```

[复测入口](../experiments/iteration/shape/__main__.py)先核对冷、热 V1 轨迹与特化计划，再对 Verilog、SystemVerilog、字级和门级 RTLIL 分别核对层次、引脚、无状态、综合前后重放及组合深度。故障版核对工具诊断和解释器首差。计时取原始作答记录，不重复发题。`collection/` 下的脚本是收卷时的现场文件，复测不调用它们。
