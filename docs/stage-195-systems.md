# 用完整进出账目核对整机镜像

[第 195 阶段](roadmap.md#从算法改进到厂家对照) · [先行登记与复跑](../experiments/stage195/systems/README.md) · [档位与质量](studies/fabric-profiles.md)

**先看第 5 拍。** [收费闸机](../experiments/stage195/systems/toll/toll.xum)边收普通票边放行加急票，必须按旧票入账 2；[设备告警](../experiments/stage195/systems/alarm/alarm.xum)边确认通知边收正常样本，必须清通知并把 0 写入历史。只看最终引脚会漏掉中途错误：第 9 拍同步复位会抹去两笔记录。

这两个小工程的完整边界是票箱到收费账本、超限检测到历史记录。不同于[分拣站](../experiments/stage183/README.md)的双钟整机，本轮只需要单个上升沿时钟。每个工程有顶层、两个独立状态模块及工程时序。手写对照将费用加法换成逐位翻转条件，或将告警选择器换成置位与保持方程；状态数、端口、时钟与输入均不变。

## 单个 Xumi 交付

在仓库根，使用现成的 [HX8K 数据](../experiments/fabric/ice/README.md)和 [GateMate 数据](../experiments/fabric/gm/README.md)。以下引脚只给数字夹具使用：

```sh
d=experiments/stage195/systems
out=$(mktemp -d)
xumi implement "$d/toll/xumi.toml" --device-data "$DATA_ROOT/hx8k-ct256" \
  --pins "$d/hx8k.json" --seed 1 --out "$out/toll"
xumi implement "$d/alarm/xumi.toml" --device-data "$DATA_ROOT/ccgm1a1-fbga324" \
  --pins "$d/ccgm1a1.json" --seed 1 --out "$out/alarm"
```

加入 `--config hand`、换新目录即可对照。原包没有完整早晚角时序，改用 `--opt` 时要求明确拒绝。原包的 `worst_known_ideal_setup_ps` 是有延迟依据的路径中最小的**理想钟建立估计**，须与 `coverage` 一起看，无数据记空。不能据此判定频率、保持或电气行为。

## 从实际字节到独立账目

[宿主入口](../experiments/stage195/systems/__main__.py)在隔离进程运行原生命令。[账目](../experiments/stage195/systems/oracle.py)按已接收序列、未决项和实收费用计算预期，不调用编译器模拟。187 拍共 373 个观察点，包括所有相邻请求组合、反复阻塞、回绕、复位以及 40 拍连续样本。第 182 拍确认最后一笔告警并写入正常样本；两位历史为 2，宽历史为 6。闸机第 183 拍放行最后一张普通票，账本为 3。再看四拍，任何额外交付都应被发现。

- [两族独立恢复](../experiments/stage195/systems/physical.py)：将镜像、接口、引脚与测试台交给参考端。先解码实际连接和寄存器，再用 Icarus 对照沿前、沿后引脚，最后才交叉审计生产布局和图。故意让闸机读新票，输出 `ready,pending,tag,total` 在第 5 拍沿后应由 `11010` 错成 `11001`；告警只看单次超限时应在第 2 拍由 `10101` 错成 `01101`。
- [压力模型独立恢复](../experiments/stage195/systems/model.py)：固定 20 位 FF、112 个四输入表，136 个数据源可接 490 个接收脚。8,573 字节按低位在前，前 40 位为寄存器使能和时钟，随后 112 组各 17 位为表使能与真值，最后是按源排列的交叉开关。直接从镜像建立组合依赖和状态更新，分别从全零与全一初态回放。缺脚、冲突、悬空地址位影响真值、少记状态、首差都要拒绝。映射、布局和报告不得决定参考行为。
- 单角时序从交叉点、各物理表脚和时钟支路独立重算。每个寄存器的时钟到达为 10～18 ps，周期 100,000 ps，高低脉宽要求分别为 20 和 30 ps，独立裕量为 49,972 和 49,962 ps。逐组比较每个捕获脚的建立和保持，再检查获选方案的资源池、分数、配置与候选排序。缺保持模型的反例与超容量拒绝分别登记，不能当布通正例。

## 如何读矩阵

`summary.json` 中，`cases` 的键形如 `alarm-15/1/timing-3`。`register_sites` 按实例和位列出所选站点，`limiting` 记录压力模型各项最差端点。先比 `positive_cases` 中同一工程的实际交付和完整回放，再看 `versus_same_seed_default`：正的 `lut`、`switches` 表示多占用，正的 `slack_ps` 表示裕量增加。`rejected`、`fault_detected`、`failed` 各自计数；首差应和实际用例身份一起保留。

[预登记](https://github.com/DreamZora/xumi/commit/effae7f02476e57daf2efb355c6577876a0494fe436dfcd2943b65b3e884dd87)固定以下矩阵。原包缺少时序场景，选档请求只计入拒绝检查。

| 任务 | 正常交付与回放 | 必须拒绝或检出 |
| --- | --- | --- |
| 每族原包 | 2 项工程 × 手写与默认 × 3 种子，另各恢复一次 | 2 次真实错误镜像的行为首差；缺场景的 18 次选档请求 |
| 单角压力模型 | 闸机与告警三种宽度各跑 11 项，另各自基础宽度恢复一次 | 2 次缺保持；告警宽 19 时需 21 个寄存器，11 项均不得交付 |

## 两族实测：较少的表不一定换来较短的路径

[Actions 53173444734](https://github.com/DreamZora/xumi/actions/runs/53173444734) 使用 [Xumi 修订 e53142d6](../experiments/stage195/systems/evidence/53173444734/ice40/revision)。[HX8K](../experiments/stage195/systems/evidence/53173444734/ice40/summary.json) 与 [CCGM1A1](../experiments/stage195/systems/evidence/53173444734/gatemate/summary.json) 各自的 12 个正例均布通并从镜像回放通过。每族的两次错误修改都在登记的首差处检出，撤回后重建的两份镜像与种子 1 原稿逐字节一致，复演仍通过。两族合计 28 份正确交付（含四次恢复）、4 份错误镜像。闸机看到最后一笔实收，告警看到第 180 拍的通知在第 182 拍确认；均核对至第 187 拍。

表中数字按默认写法 → 手写方程列出，三元组依次为种子 1、7、41。位置只含业务 LUT 和 4 个 FF，HX8K 可选 7,680 处，CCGM1A1 可选 20,480 处；GateMate 每次另用 5 个输出桥。裕量只统计有数据的理想钟建立路径，不能跨器件比较。

| 器件与整机 | 业务位置 | 布线开关 | 已知最差裕量（ps） |
| --- | ---: | --- | --- |
| HX8K 闸机 | 13 → 12 | 115 / 121 / 125 → 117 / 118 / 124 | 90541 / 90989 / 90989 → 90541 / 90989 / 90864 |
| HX8K 告警 | 11 → 12 | 108 / 115 / 112 → 109 / 111 / 111 | 90821 / 91180 / 90680 → 90624 / 91180 / 90680 |
| CCGM1A1 闸机 | 26 → 21 | 403 / 422 / 416 → 318 / 333 / 324 | 81141 / 81620 / 82086 → 83916 / 83063 / 82744 |
| CCGM1A1 告警 | 23 → 22 | 336 / 343 / 348 → 317 / 337 / 351 | 82722 / 82667 / 80800 → 82335 / 80847 / 79355 |

GateMate 的手写费用方程三个种子都少占 5 处，已知最差裕量分别增加 2,775、1,443、658 ps。种子 1 的最慢已知路径从 `ledger.earned[0] → ledger.earned[1]` 转至 `box.full → box.kind`。反过来，告警手写版虽少占 1 处，三个种子的已知最差裕量都下降。种子 7 的 `sensor.raised → recorder.samples[0]` 从 17,333 ps 延长至 19,153 ps。

[IceStorm 原件](../experiments/stage195/systems/evidence/53173444734/ice40/native.tar.gz)中，时钟脚缺弧影响四条时钟路径。[Peppercorn 原件](../experiments/stage195/systems/evidence/53173444734/gatemate/native.tar.gz)中，闸机缺 11 条输入和 1 条直通路径的时延，告警缺 15 条输入和 1 条直通路径的时延。两包都缺早晚角场景，显式九档在两项工程上各拒绝 18 次且未发布。手写修改的差值不能当作编译器跨阶段优化收益。两包均未签核，不判厂商速度，不操作板卡。

从各自归档中的 `systems195/工程-位宽/种子/变体/` 查原输入、镜像、布局、解码结果和逐沿回执；拒绝项查 `stderr`。第三方模型与工具版本见 [iCE40 清单](../experiments/stage195/systems/evidence/53173444734/ice40/packages.tsv)和 [GateMate 模型来源](../experiments/stage195/systems/evidence/53173444734/gatemate/model-source)。

## 压力模型的首次偏差：具名开关与图内编号

[Actions 53174196056](https://github.com/DreamZora/xumi/actions/runs/53174196056) 的修订 `d5321c4832213b347a6fefb2f765e9328836042340a0a2ab4940cdc6e6601e3a` 在[原始汇总](../experiments/stage195/systems/evidence/53174196056/summary.json)中留下 8 项回放通过、13 项受控拒绝、38 项失败。36 项显式选档和两次恢复都在获选键核对时失败，不能计为通过。

[首错](../experiments/stage195/systems/evidence/53174196056/toll-2/1/area-1/failure.log)是闸机、种子 1、`area-1`。[原布局](../experiments/stage195/systems/evidence/53174196056/toll-2/1/area-1/chip/layout.json)中时钟网 0 的四条边是 `[0,4]、[0,1]、[0,6]、[0,2]`；[获选键](../experiments/stage195/systems/evidence/53174196056/toll-2/1/area-1/winner-key.json)（摘自 `chip/report.json` 的 `optimization.winner`）则使用按名称排序的 `s21、s22、s24、s26`。[核验器](../experiments/stage195/systems/model.py)改用配置位地址独立还原名称：时钟开关为 `20 + 分支`，数据开关为 `1944 + 490 × 数据源序号 + 接收脚序号`。布线与字节仍先按实际连接检查。

## 压力模型复测：相同状态与引脚，允许重新选择表和位置

[Actions 53175711569](https://github.com/DreamZora/xumi/actions/runs/53175711569) 在 `a84bf3c4` 复验更正后的具名开关核对。[逐项结果](../experiments/stage195/systems/evidence/53175711569/summary.json)为 44 项正常交付、2 次撤回恢复、13 次预期拒绝。四组均有默认、手写和九档的完整逐拍回放，38 项旧失败均重新执行。两次缺保持弧及全部 11 次超容量请求都拒绝，未交付半包。[原始镜像和对应电路、布局及请求](../experiments/stage195/systems/evidence/53175711569/deliveries.tar.gz)按工程、宽度、种子、选项存放。原始状态与路径由独立检查器从字节重建。

| 工程（寄存器压力） | 默认 → timing-3 最小建立裕量，ps | 表数 | 选中开关 |
| --- | ---: | ---: | ---: |
| 闸机（20%） | 89,178 → 89,680 | 9 → 9 | 41 → 41 |
| 告警（20%） | 90,378 → 90,578 | 7 → 7 | 37 → 37 |
| 告警（60%） | 90,478 → 90,678 | 15 → 15 | 93 → 93 |
| 告警（85%） | 89,978 → 90,278 | 20 → 21 | 128 → 131 |

闸机交换表脚并移动两位账本状态，最小建立裕量增加 502 ps；告警基础宽度保留原覆盖，移动两位检测状态，增加 200 ps。85% 压力下选择组合复制，增加一个表、三个开关换取 300 ps。四组的保持余量仍为 50 ps，高、低脉宽余量分别为 49,972、49,962 ps。这是固定数字模型的单角比较；真实器件尚未提供可用于九档判定的完整场景。

## 哪一位寄存器真的搬了？

使用[原生目录比较](stage-196-inspect.md#比较两次物理交付)读取同一份器件数据和两个输出目录。只要器件数据相同，不需要源码、原宿主工具或之前的运行环境。例如，按上面的命令交付闸机默认稿，再用 `--config hand` 生成 `"$out/toll-hand"`：

```sh
xumi device diff "$DATA_ROOT/hx8k-ct256" "$out/toll" "$out/toll-hand" --instance ledger
```

[Actions 53212983206](https://github.com/DreamZora/xumi/actions/runs/53212983206) 在 `075ae7fb` 上按[同批回放判据](../experiments/stage195/compare/README.md)复核两个完整工程。两族旧包各 14 项原稿、手写及撤回交付通过；各拒绝 18 项缺场景请求并检出两项行为错误。六组实例比较分别读取两份原始交付及显式器件包，逐项核对原回放结果。以下为三种子 1、7、41 各自的两位状态中有多少位换了位置。

| 实例 | [HX8K](../experiments/stage195/compare/evidence/53212983206/ice40/compare.json) | [CCGM1A1](../experiments/stage195/compare/evidence/53212983206/gatemate/compare.json) |
| --- | ---: | ---: |
| 闸机 `ledger` | 1 / 2 / 1 | 2 / 2 / 2 |
| 告警 `recorder` | 2 / 0 / 2 | 2 / 0 / 2 |

以 HX8K 种子 1 为例，`ledger.earned[0]` 仍在 `X10Y30/dff5`，`ledger.earned[1]` 从 `X11Y29/dff3` 搬到 `X13Y31/dff6`。同次整片镜像有 199 个字节不同，不应归因于这一个寄存器。两侧都还有 4 条路径缺时延。各组原件见 [HX8K](../experiments/stage195/compare/evidence/53212983206/ice40/deliveries.tar.xz) 和 [CCGM1A1](../experiments/stage195/compare/evidence/53212983206/gatemate/deliveries.tar.xz)。

[Actions 53212614032](https://github.com/DreamZora/xumi/actions/runs/53212614032/job/164784762665) 用 `bd0eb9ba` 在[单角模型](../experiments/stage195/compare/evidence/53212614032/compare.json)对照默认稿和时序三级。两例的选中寄存器都未搬移，整机镜像却分别改变 76、32 字节。截短路径为 `ledge` 或 `recorde` 时，三种数据均明确拒绝；恢复后能查到正确实例和原名。
