# GateMate 计数器：只换器件数据，配置槽从 29 减到 14

**对这个四位计数器，优先用带表内寄存的试用包。** 三个种子都减少了 15 个 CPE 槽（51.7%），
包括四个输出桥在内。四位状态仍在同一上升沿更新；每一份镜像都独立验证了复位、暂停与回绕。
这解决了[上次厂商对照](stage-197-quality.md)暴露的**配置槽数**差距。没有本轮同质量计时，
也没有完整时序签核，不能把旧版交付耗时移到新版硬件上。

2027-01-01 · [Actions 53187122904](https://github.com/DreamZora/xumi/actions/runs/53187122904/job/164703833470)
· [Xumi 0.1.0-alpha.1，`ae0c7775`](../experiments/stage187/gm/evidence/53187122904/revision)
· [预登记、制包与复跑](../experiments/stage187/gm/README.md#第-197-阶段追加预登记同一计数器上的树与表内寄存)

## 位置和路径分别改善了多少

同一 release 程序、[同一工程](../experiments/stage181/pulse_count.xum)、CCGM1A1-FBGA324、
[七个引脚](../experiments/stage181/pulse_count.ccf)、10 MHz、默认求解方式。
表中三列均为**本次** [逐项记录](../experiments/stage187/gm/evidence/53187122904/summary.json)，
三元组按种子 1 / 7 / 41 排列。位置按独立解码后含非零配置字段的块坐标与槽号去重。

| 指标 | 原包 | [树形包](stage-187-gm.md) | 树形加表内寄存 |
| --- | ---: | ---: | ---: |
| 配置 CPE 槽数，各种子相同 | 29 | 17 | 14 |
| 组合 LUT2 / 组合树 / 带寄存的 LUT2 / 独立 FF / 输出桥 | 21 / 0 / 0 / 4 / 4 | 4 / 5 / 0 / 4 / 4 | 2 / 4 / 4 / 0 / 4 |
| 已选开关数 | 376 / 371 / 372 | 261 / 255 / 265 | 225 / 222 / 219 |
| 已知同域最长路径，ns | 23.581 / 20.167 / 19.278 | 13.596 / 13.473 / 12.956 | 8.112 / 8.332 / 9.124 |
| 镜像字节 | 8,030 / 7,517 / 8,135 | 6,911 / 7,089 / 6,608 | 5,750 / 5,135 / 5,958 |

**省下的是外部走线和独占位置。** 原包的独立 FF 已占用一张只做直通的 LUT2。
[新描述](../experiments/stage187/gm/pack.py)把它的四个初始化位交给映射器，保留时钟、输出选择与排他资源。
四处现在读出 `INIT=4`，按低位地址先读是 `[0,0,1,0]`。I0 接复位，I1 接原先的下一值，
实现 `!rst & I1`。这仍是同步清零，不是异步引脚。每处只合并一张二输入表；不能把整棵树当任意四输入寄存表。

种子 1 的原包与新包，最慢已知同域路径都是 `count[0] → count[3]`：
原包的 7 段线共 18,674 ps，单元弧合计 4,907 ps；新包只剩 3 段线，
`2596 + 1189 + 2027 = 5812` ps，加上时钟至 Q、两级逻辑和末端 I1 建立要求
`475 + 609 + 597 + 619 = 2300` ps，合计 8,112 ps。种子 7 的新瓶颈在
`count[0] → count[2]`，种子 41 在 `count[1] → count[2]`。

[之前的推荐套件](stage-197-quality.md)按相同槽计数得到 14 / 15 / 15。
本次为 14 / 14 / 14。仅就该指标，种子 1 持平，其余各少一处。推荐套件用专用加法器，
本方案没有。两边没有在本次重新配对，不能从槽数推断总体资源占优，也不能跨时序模型比较频率。

## 为什么能相信这 14 个槽

- **先读字节，再对账。** [解码器](../experiments/stage197/quality/replay.py)从镜像和独立引脚恢复真实驱动与单元，
  由[测试台](../experiments/stage181/pulse_count_tb.v)逐沿核对。9 份主试验和换脚、改步长、撤回共 12 份
  均通过 24 拍。随后才对照网表、布局和 [7,003,384 条开关记录、6,166,960 个配置位](../experiments/stage187/gm/evidence/53187122904/devices.jsonl)。
- **原故障能拒绝。** [反例记录](../experiments/stage187/gm/evidence/53187122904/faults.json)中，
  三种包各自交换低两位的判读都在更新 1 读到 2 而非 1，损坏帧均被 CRC 拒绝。
  新包在实际换脚、步长变为 3 时旧预期分别读到 2、3；撤回后镜像与种子 1 的原候选逐字节一致。
- **不拿测量值修预期。** [首次错误](../experiments/stage187/gm/evidence/53185555446/failure.log)
  来自把下一条物理弧当成本条，I1 建立手算少了 5 ps。
  [独立读取九条时延记录](../experiments/stage187/gm/evidence/53187122904/sampled-timing.json)
  后，I0 取 `max(554,420)+100=654`，I1 取 `max(519,380)+100=619` ps；
  检查端先拒绝原 614 ps 再复核实际数据包。详见[字段位置与首次输入](../experiments/stage187/gm/README.md#首次偏差表内寄存-i1-的建立时间)。

**时序边界。** 每份都有四条可估计的同域路径。使用同一 [Peppercorn 1.15](../experiments/stage187/gm/evidence/53187122904/SOURCES)
的 `worst_spd` 末列、两半较慢者与理想参考钟，逐开关核算。八条输入路径仍缺延迟，四条输出路径无外部约束，
保持与偏斜未测。未做九档标定、完整厂商计时、板卡和电气试验。

## 自己复验

已备纯数据包时照[技能示例](../.agents/skills/xumi/references/logic-gm.md#对比同一计数器的三份镜像)运行。
全量核验使用手动 Actions 的 `validation=targets`、`target_scope=187`。
[归档](../experiments/stage187/gm/evidence/53187122904/counter.tar.gz)保留逐稿输入、交付、解码、
行为记录及故障。工具见[安装清单](../experiments/stage187/gm/evidence/53187122904/packages.tsv)
与[单元模型修订](../experiments/stage187/gm/evidence/53187122904/model-source)。
例如从仓库根查看种子 1 的新包回放和实际路径：

```sh
archive=experiments/stage187/gm/evidence/53187122904/counter.tar.gz
tar -xOzf "$archive" counter-197/sampled-1/decoded/reference.log | tail -3
tar -xOzf "$archive" counter-197/sampled-1/report.json |
  jq '.timing_analysis.paths | map(select(.class == "same_clock")) | max_by(.delay_ps)'
```
