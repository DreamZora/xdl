# GateMate：同一块掩码 RAM，从 77 个 CPE 槽降到 65 个

**Xumi 编译器和工程不变，只换器件描述。** 带表内寄存的树形包把 11 个状态位各自的复位选择放进寄存器前的表，另有两棵树处理控制信号。三个种子都省下 12 个 CPE 槽（15.6%）。解码后的每份镜像仍用 1 块 20 Kbit RAM、11 个触发器、55 个引脚，没有加拍。

## 读包成功，为什么综合仍找不到 RAM？

[独立预登记](../experiments/stage197/quality/ram.md) · [Actions 53220348850](https://github.com/DreamZora/xumi/actions/runs/53220348850/job/164809231734) · [Xumi 0.1.0-alpha.1，受测修订 5239ae24](../experiments/stage197/quality/evidence/53220348850/revision) · [工具版本](../experiments/stage197/quality/evidence/53220348850/packages.tsv)

旧 P 把器件改为 schema 2，32 个 RAM 站点和时序表却保留 schema 1 的 `ram_hold_2048x10`。它能通过 `device check`，实际[工程](../experiments/stage181/masked_bank.xum)却在第 8 行报 [E_IMPLEMENT](../experiments/stage197/quality/evidence/53220348850/legacy.json)：无法匹配存储行为和写掩码。结构完整不代表能实现指定的存储。

- 原包 B 的写使能和十位掩码均高有效，写入时读口保持。schema 2 匹配时还需明确两个极性。首轮试验在隔离目录把旧 P 的站点及对应时序键改为 `ram_hold_2048x10:we-high:mask-high`，作为 P2。沿用原有开关数据、互斥要求、配置位和时序值。
- [实际恢复](../experiments/stage197/quality/replay.py)只用镜像、引脚与独立模型。观察 A0 端口而非由地址推断半块；每组十字节前五字节是 A0 连续四个 10 位字。先核对初值、真实写入和输出，再读生产布局，检查整片 6,166,960 个配置位、7,003,384 条开关记录和逐脚时序。

## 硬件成本和同域时序

[首轮八份交付](../experiments/stage197/quality/evidence/53220348850/summary.json)含三组配对、初值更改和撤回。CCGM1A1-FBGA324，10 MHz。表中按 B → P2 列示。[推荐套件](stage-197-quality.md)是既有验收门槛，未在本轮重新计时。

| 种子 | 推荐套件槽数 | CPE 槽 | 已选开关 | 镜像字节数 | 已知最长同域路径 ns |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 77 | 77 → 65 | 1,428 → 1,309 | 49,456 → 45,212 | 14.849 → 10.969 |
| 7 | 71 | 77 → 65 | 1,431 → 1,290 | 48,130 → 45,682 | 14.334 → 11.161 |
| 41 | 70 | 77 → 65 | 1,429 → 1,345 | 48,904 → 45,432 | 15.274 → 10.921 |

两侧均有 58 个桥接半块，按坐标去重后是 40 个槽。B 另有 26 个 LUT 和 11 个独立 FF。P2 选中 `memory-0-compact-registered`，另有 12 个 LUT、2 棵树、11 个表内寄存器。P2 在种子 1、7 把 RAM 从 (97,65) 移到 (97,49)；种子 41 保留原位置。

**已知的 11 个同域状态端点都过了建立估计，外部时序仍不全。** 从布局、实际连线和[采样时延](../experiments/stage197/quality/evidence/53220348850/sampled-timing.json)复算。原来复位到 `cells$valid.D` 的一项，在 P2 分别到达 I0、I1。输入缺时延记录从 49 变成 50。种子 1 还多一条输出缺时延：`q[7]` 对应路径中的开关 `[582198,0]`。其余 19 条输出没有外部预算，另两个种子各有 20 条输出没有预算。未核对真实时钟偏斜、保持、上板或同等质量下的厂商性能。

### 为什么片内逻辑到输出也经过 IOES

按 `[源线号,序号]` 在[同一开关表](../experiments/stage197/quality/evidence/53220348850/legacy.json)中定位 `[582198,0]`，该开关的唯一写入是 3,379,897，即 `位址 × 2 + 值`。位 1,689,948 在每行 82 块、每块 896 位的阵列中对应 (0,23) 的局部位 92。按[选择字段](../experiments/fabric/gm/switches.py)拆成第 2 个 IOES 的第 5 平面，解包原件 `P2-1/decoded/decoded.txt` 的 `.tile 0 0 23` 确有 `IOES2.SB_IN_05 1`。

这次是[边缘回注](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4178-L4223)：[选择 1](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3793-L3799)经 `ALTIN_05` 折回交换盒，不经过输入焊盘；0 才接 IOSEL。两项都使用[默认的 `del_dummy`](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3538)。没有资料说明相邻开关已覆盖这段，不能用 I/O 延迟链或相邻路径估计来填零。[已有输入接收脚复核](stage-189-coverage.md)只查输入源，不能代替这次输出方向的核对。

## 写入和故障检查

- [独立测试台](../experiments/stage181/masked_bank_tb.v)每次检查 4,125 个样本、13 次有效写、30 个实际写入位。每个复位沿核对写屏蔽，每个沿后都查所选存储字和两级输出。
- [故障记录](../experiments/stage197/quality/evidence/53220348850/faults.json)：调换掩码 0、1，B 和 P2 都在第 2,050 号样本首笔单比特写被拒绝。破坏 CRC 后解包失败，恢复原件后回放通过。首字从 `017` 改为 `016`，新预期通过，旧预期在第 0 号样本就检出存储内容不同；撤回后镜像逐字节相同。
- [首轮原件](../experiments/stage197/quality/evidence/53220348850/ram.tar.xz)保留主机恢复的 Verilog、解包记录、镜像和生产报告。查看种子 1 的首个未计时输出，可读取 `ram-197/P2-1/report.json` 中 `timing_analysis.routes[44].missing`。

## 从源头制包后复测

[Actions 53221792082](https://github.com/DreamZora/xumi/actions/runs/53221792082/job/164813950994) 使用 [Xumi 6d59e2eb](../experiments/stage197/quality/evidence/53221792082/revision)，在没有工程输入的[制包器](../experiments/stage187/gm/pack.py)中同时升级 `…-tree-2` 和 `…-tree-sampled-2`。原包 B 仍按 schema 1 交付。用新包时不需修改 Xumi 源码、约束或 RAM 初值。可直接运行[技能示例](../.agents/skills/xumi/references/logic-gm.md#同一包还要放掩码-ram)。

- [本轮九份存储交付](../experiments/stage197/quality/evidence/53221792082/summary.json)直接使用三份器件数据。两种树形包的 32 处存储站点配置、引脚、资源及 33 处建立、10 处时钟至输出弧均与 B 对应。上表三个种子的槽数、开关数、镜像字节数及最长同域路径均复现，时序缺项也复现。
- 另交付种子 1 的纯树形包，恢复 11 处独立 FF、11 个 LUT、13 棵树及 40 个桥槽，共 75 个槽，1,390 条开关，47,064 字节。同域最长 11.784 ns，仍有 49 条输入缺延迟和 20 条输出无约束。种子 1 的 77 → 75 → 65 对比，表明这例的主要节省来自表内采样；纯树形包的其他种子没有参加这个存储试验。
- [仅改回存储签名的错稿](../experiments/stage197/quality/evidence/53221792082/missing-polarity.json)重现原报错。[掩码、初值、校验和撤回](../experiments/stage197/quality/evidence/53221792082/faults.json)均按原判据检出并恢复。已有[计数器](../experiments/stage197/quality/evidence/53221792082/counter-197.json)和[树形逻辑](../experiments/stage197/quality/evidence/53221792082/tree-187.json)对照分别维持 29 → 17 → 14、5 → 3 槽。
- 复查[全部存储交付](../experiments/stage197/quality/evidence/53221792082/ram.tar.xz)和[逻辑交付](../experiments/stage197/quality/evidence/53221792082/logic.tar.xz)时，按[器件来源](../experiments/stage197/quality/evidence/53221792082/SOURCES)、[参考模型](../experiments/stage197/quality/evidence/53221792082/model-source)与[工具版本](../experiments/stage197/quality/evidence/53221792082/packages.tsv)区分环境。本轮无板卡，只对本工程和固定种子的资源与行为负责，不换算厂商速度。
