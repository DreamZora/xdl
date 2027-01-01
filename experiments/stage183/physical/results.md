# 两家器件都能从原生镜像还原这条审计通路

[首轮 Actions 53146820671](https://github.com/DreamZora/xumi/actions/runs/53146820671) 的 [HX8K-CT256](https://github.com/DreamZora/xumi/actions/runs/53146820671/job/164576835951) 与 [CCGM1A1-FBGA324](https://github.com/DreamZora/xumi/actions/runs/53146820671/job/164576835748) 各生成 12 份原生镜像。**24 份均从镜像独立恢复互连、执行 67 个观察点，并通过物理连接审计。** 18 次错配全部在第 5 拍沿后首次检出。硬件范围是 [receipt_meter](receipt_meter.xum) 与整机同一份 [audit](../audit.xum)，不包括整个双时钟分拣系统。

[冻结候选](https://github.com/DreamZora/xumi/commit/42a2ac085921f420c093131fe9a2d1ed28c28b8432644d043f0ba2df95102063) 为 `42a2ac085921f420c093131fe9a2d1ed28c28b8432644d043f0ba2df95102063`；[实际受测修订](https://github.com/DreamZora/xumi/commit/6a377abd04dac4ad99e9978bf84d0d518d2deef924a1a67ec3945939b0023490) 为 `6a377abd04dac4ad99e9978bf84d0d518d2deef924a1a67ec3945939b0023490`，其差异只在两组独立验收输入与检查器。Ubuntu 26.04 x86-64，运行入口与工具见[复验方法](README.md)。

## 改逻辑和换脚的结果可区分

[基线判据](plan.md)与[原生追加判据](native-plan.md)固定 100 ns 主钟、10 个引脚、5 位状态。普通版在两项作业中按[独立账目](commits.jsonl)核对了上升沿前后的挂起位与计数（首次复位前除外）。[同修订的静态 ORC 检查](../evidence/53146815694/orc/checks.json)另核对了全部 34 拍。

[隔离生产](../../stage175/native/run.py)只用单个 Xumi、运行库、[工程输入](build.toml)、[HX8K](hx8k.json) 或 [GateMate](ccgm1a1.json) 的引脚表及各自两份器件数据。独立参考端只接收镜像、引脚约定与[测试台](bench.v)，由 IceStorm 或 Peppercorn 反解，Icarus 12.0 回放。此后才按实际选择的配置位、站点、驱动与布线图核对交付。

| 每个种子独立生成 | 34 拍后的计数 | 错配时第 5 拍沿后首差（挂起位、计数拼为 5 位） |
| --- | ---: | --- |
| 原稿 | 2 | 用三倍预期：应为 `10011`，实际 `10001` |
| 只将审计叶的增量从 1 改为 3 | 6 | 用原预期：应为 `10001`，实际 `10011` |
| 只交换 `count[0]` 与 `count[3]` 的管脚 | 2 | 用旧引脚表：应为 `10001`，实际 `11000` |
| 撤回修改、重新生成 | 2 | 同种子的电路、布局和镜像均逐字节恢复 |

[HX8K](../evidence/53146820671/hx8k/native-rejections.json) 和 [GateMate](../evidence/53146820671/ccgm1a1/native-rejections.json) 拒绝记录均包含错封装、重复占用引脚和缺少审计叶，且未发布残留产物。将三倍增量的回执配给原稿镜像也被 [HX8K](../evidence/53146820671/hx8k/native-mixed_report.json) 和 [GateMate](../evidence/53146820671/ccgm1a1/native-mixed_report.json) 的检查器拒绝。

## 原生实现与时序覆盖

[HX8K 明细](../evidence/53146820671/hx8k/implementations.json)与 [GateMate 明细](../evidence/53146820671/ccgm1a1/implementations.json)按种子和变体保留设备、工具、约束、文件身份、实际资源、配置信息与首差。HX8K 映射 7 个逻辑 LUT、5 位触发器，占用 12 个逻辑位置；GateMate 映射 24 个逻辑 LUT、5 位触发器，连同寄存器透传与输出桥接共解码 34 棵物理 LUT 树。两家逻辑单元结构不同，不能把 LUT 数量直接换算为面积比。

| 原稿，种子 1 / 7 / 41 | HX8K-CT256 | CCGM1A1-FBGA324 |
| --- | --- | --- |
| 镜像字节 | 135096 / 135096 / 135096 | 10325 / 9735 / 10176 |
| 已用开关 | 117 / 121 / 122 | 440 / 441 / 449 |
| 其中时延未知 | 0 / 0 / 0 | 68 / 68 / 58 |
| 缺少时延的互连段数 / 全部接收脚 | 0/40，0/40，0/40 | 54/63，49/63，46/63 |
| 最长完整同域数据路径（ns） | 5.547 / 5.533 / 4.873 | 无完整见证 |
| 理想同钟下最小已知建立余量（ns） | 94.453 / 94.467 / 95.127 | 无法计算 |

逐项读取原始 `native/种子/变体/chip/report.json` 的 `timing_analysis.paths`，按 `arcs` 和 `routes` 索引加总单元与互连时延；任一项缺失，整条见证记为未知。以 HX8K 种子 1 的 `posted → ledger.total[2]` 为例，单元弧 541 + 316 + 400 + 470 ps，互连 2268 + 962 + 590 ps，总计 5547 ps。用 [100 ns 预算](period.xumt)扣减得 94453 ps。只换引脚后，三份最长完整同域路径为 4.957 / 4.873 / 4.922 ns。这里只复算本次报告列出的路径，未重新表征器件。

- **HX8K**：22 条路径见证里 4 条同钟数据路径完整。时钟输入 PAD 缺 1 条单元弧，影响 5 条时钟分支；8 条输入和 5 条输出见证没有外部预算。
- **GateMate**：68 条单元弧都有值，但 22 条见证全部经过时延缺失的开关，包括 4 条同钟数据路径。以原稿种子 1 为例，`ledger.total[0]` 的反馈路径有 5 个缺时延的开关，首个在 `$lut18.I0` 所在互连，源线 1707166、邻接下标 1。此时 `negative_slack=0` 不表示 10 MHz 达标。补齐开关表后须按相同输入重算。
- 两家均未测保持、时钟偏斜和实板烧写、启动、电气行为。时序状态均为 `not_verified`。

## 外部实现只作独立对照

使用同一工程、10 个引脚及 10 MHz 约束，另走 Yosys 0.52、nextpnr 与各家打包工具。三种子下，映射、布线及恢复配置后的模型分别通过全部 67 个观察点。恢复配置仍借用参考布线图。下表只反映这条外部链的同域建立估计，不替代原生结果。

| 参考回执 | 种子 1 | 种子 7 | 种子 41 |
| --- | ---: | ---: | ---: |
| [HX8K](../evidence/53146820671/hx8k/external.json) | 3.161 ns | 2.475 ns | 3.161 ns |
| [GateMate](../evidence/53146820671/ccgm1a1/external.json) | 4.246 ns | 4.818 ns | 4.392 ns |

两家均拒绝错封装、缺模型、错时钟周期、损坏镜像、混用种子回执和交换复位引脚；删去时钟到 Q 弧也被检出。恢复后以种子 41 重建核验。分项状态及耗时见 [HX8K](../evidence/53146820671/hx8k/summary.json) 与 [GateMate](../evidence/53146820671/ccgm1a1/summary.json)。
