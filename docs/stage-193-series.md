# 第 193 阶段：连续改价、改接、换脚与收紧时序

[预登记与 Actions 入口](../experiments/stage193/series/README.md) · [第一轮单表计时与 RAM 回放](stage-193-results.md) · [物理会话和检查点](stage-193.md)

上一轮证明改真值和初始化时能保留完整布线。这一轮在同一个多文件工程中连续改动，重点检查旧解哪些部分已经失效。每份新稿都用同一构建的独立进程从头交付，并与常驻结果分别核验。单次改稿累计等待包括首次启动、保存和恢复检查点、失败和重试；结果用于观察本次序列的回本点，不与上一轮的 102 对热真值计时混算。

## 一条支路的新负载

在 HX8K 与 CCGM1A1 上跑[收费闸机](../experiments/stage195/systems/toll/)。先调价，再把 `tag` 输出改接到票箱满信号。此时票种仍决定应收费用，满信号新增一个接收端，寄存器和接口不变。显式 `--solver branch` 需要保留仍在使用的支路，重查新的接收路径。随后换两根输出引脚、收紧时钟周期、尝试没有完整时序角支持的显式选档并恢复。按原价、旧接线、旧引脚分别复验旧预期在哪一拍首次失败。

[多文件审计账本](../experiments/stage183/physical/native-plan.md)用默认求解方式，先改叶模块步长，再换回原算法并重排输出脚。插入错误封装后重发最近的合法输入，核对上一次成功的时序与传输是否仍然可用。两个系统的最终撤回都要求与原版逐字节一致。局部重布与干净重建可以选择不同走线；此时两份镜像都须从实际字节恢复，逐个核对接收脚、导通、时延、缺项和业务结果。

## 保持同名同拓扑，仅改变速度数据

[九通道模型](../experiments/stage185/hardware/lanes/)在 900 ps 下，站 8 的最长路径原为 880 ps。把出口最大延迟从 780 改为 810 ps，旧方案即使逻辑、位置、所有开关编号都没变，也会出现 10 ps 违例。换进程显式读入检查点后必须淘汰旧方案。换档、压到无合法解、再切回原包时，均从新镜像解出实际胜者，并与独立穷举的逐端点建立、保持和占用核对。该数字模型不代表某款实片存在相应速度级。

复用报告的 `timing` 对照[端点及角](stage-193-timing.md)，`transfer` 对照[已发送和重组帧](stage-193-frames.md)。命中量不能代替解码或时序检查。两族旧器件包仍按已有覆盖报告，保持、偏斜与实板均不作签核。

## 实测：两族均只重搜了一个接收脚

2027-01-01 · [Actions 53179066600](https://github.com/DreamZora/xumi/actions/runs/53179066600) · [程序与验收源码 5fa1d946](https://github.com/DreamZora/xumi/tree/5fa1d946442285072a2dfb5b9313f25ddd85416b3466a8d299a6ec53d83541cd) · [iCE40 逐项结果](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/summary.json) · [GateMate 逐项结果](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/summary.json)

每族 31 步，每步各交给常驻与独立新进程一次。28 步双方交付，3 步双方按预期拒绝，未发生额外失败。真实器件上，每族每条路径分别从镜像回放了 7 份完整收费闸机和 5 份审计账本。只有改接 `tag.I` 的一步，增量与全量的布局、镜像不同。两种布局都通过实际导通、连线和单元时延复算，且业务结果一致。

**收费闸机。** 加急票改为 3 后，两族都保留 `ticket_slot` 特化，重建 `fare` 和顶层，因拓扑变化重新布局布线。随后只改接 `tag.I`，两份子模块均可复用；两族的 25 条时序路径均只重算 1 条。以下各格为干净重建 → 常驻改接，固定种子 1、单线程支路求解器。搜索次数包含重试。

| 目标 | 保留接收脚 | 搜索次数 | 访问候选开关 | 实占开关 | 最长已知同域路径 | 本次等待 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| HX8K-CT256 | 37 / 38 | 38 → 1 | 88,374 → 3,318 | 107 → 117 | 6.110 → 4.992 ns | 279.84 → 8.39 ms |
| CCGM1A1-FBGA324 | 52 / 53 | 54 → 1 | 1,012,706 → 7,516 | 381 → 370 | 17.471 → 17.410 ns | 1,273.20 → 68.13 ms |

- **HX8K**：[增量](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/toll/live/load/chip/report.json)比[全量](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/toll/clean/load/chip/report.json)多用 10 条开关，`box.full → tag` 输出路径从 6.804 增至 8.011 ns。时钟输入弧缺失仍影响 4 条时钟路径。保留 13 / 15 个发送帧，其中 10 帧续算 CRC，负载和校验各重组一帧。
- **GateMate**：同一输出在[全量](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/toll/clean/load/chip/report.json)中缺延迟，[增量](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/toll/live/load/chip/report.json)可估计为 6.936 ns。两份结果分别有 13 和 12 条路径缺延迟，不能把缺项当作零。增量保留 227 / 232 个发送帧，重组 3 个负载变化帧，新启用 2 帧，另有 20,999 帧未触发。

随后换脚和改周期均使物理提案失效，三个工程特化仍可复用。100 ns 收至 50 ns 后，最小已知同域裕量在 [HX8K](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/toll/live/tight/chip/report.json) 从 94.431 降为 44.431 ns，在 [GateMate](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/toll/live/tight/chip/report.json) 从 80.104 降为 30.104 ns。旧包缺少早晚角，显式要求 `timing-3` 均拒绝；再次提交刚才的 50 ns 稿，25 条路径和实际发送的帧全部复用。

每稿 187 拍、373 个观察点。[旧单价](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/toll/live/price/old-reference/replay.log)、[旧接线](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/toll/live/load/old-reference/replay.log)均在第 5 拍沿后首次拒绝，[旧引脚](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/toll/live/repin/old-reference/replay.log)在第 2 拍沿后拒绝。第 183 拍最后收取 1，改价后模四余额为 0；撤回后为 3。

**审计账本。** 改步长与换引脚的旧预期都在第 5 拍沿后拒绝，分别读到 [`10011`](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/audit/live/triple/mismatch/replay.log) 和 [`11000`](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/audit/live/repin/mismatch/replay.log)，原预期为 `10001`。每稿通过 67 个观察点；最终计数按原稿、三倍步长、换脚、拒绝错封装后重发、撤回依次为 2、6、2、2、2。重发时 [HX8K](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/audit/live/retry/chip/report.json) 的 123 条开关和 [GateMate](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/audit/live/retry/chip/report.json) 的 458 条开关均保留，双方各复用 22 条时序路径及完整发送数据。

## 同名换速淘汰旧解；改回原包后九档均按预期选站

两族作业另各跑了一次相同的数字模型。周期从 1,000 收至 900 ps，面积三级从站 1 改选站 8。跨进程读入原检查点，换用同名、同修订名的慢速包后，旧站 8 [建立裕量为 −10 ps](../experiments/stage193/series/evidence/53179066600/ice40/edit-series/lanes/live/slower/chip/report.json)，程序按器件变化重算，改选站 5。再选时序三级转至站 4；339 ps 时[全部候选被拒](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/lanes/live/impossible/rejection.json)。恢复 900 ps 后保留 [`bench` 角、2 条路径及 9 字节完整帧](../experiments/stage193/series/evidence/53179066600/gatemate/edit-series/lanes/live/recovered/chip/report.json)。从该检查点切回原包时也重新计算。恢复 1,000 ps 后，按[九档预登记顺序](../experiments/stage185/hardware/README.md#同一张表九条路)，从实际字节解出站 1、8、5、3、6、0、2、7、4。

## 包含启动、失败与撤回的累计等待

每行是一组固定顺序的单次实测，单位 ms。常驻列包含显式保存检查点，模型组还计入两次换包重启。两列都计入拒绝和纠正后的请求。回本按实际输入变化次数计算，不把失败重发记成新修改。

| 运行作业 | 序列 | 步数 | 逐稿新进程 | 常驻 | 回本次数 |
| --- | --- | ---: | ---: | ---: | ---: |
| iCE40 | 闸机 | 8 | 2,288.56 | 447.90 | 1 |
| GateMate | 闸机 | 8 | 10,562.80 | 4,487.12 | 0 |
| iCE40 | 账本 | 6 | 1,668.06 | 371.34 | 1 |
| GateMate | 账本 | 6 | 7,258.50 | 3,294.04 | 1 |
| iCE40 | 数字模型 | 17 | 183.25 | 89.11 | 3 |
| GateMate | 数字模型 | 17 | 104.35 | 82.41 | 9 |

真实器件只有默认和显式支路两条指定流程，九档与速度变化在小架构上完成。以上整机序列未按多种子两窗计时，不能从单次累计等待推断稳定提速；真实器件的缺弧、保持与偏斜也未签核。
