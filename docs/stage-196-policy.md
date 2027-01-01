# 第 196 阶段 · 九档如何选择扫描线电路

**F97 本次第三轮独立接入通过。** 九档从同一组 25 个合法实现中选出了 9 种不同的硬件。均衡二级相对一级多占 3 份资源，开窗建立裕量增加 104 ps；再升一级只换跨接线，又多占 3 份，增加 80 ps。电路仍每拍接收一个点。

[Actions 53197065018 首次开题](https://github.com/DreamZora/xumi/actions/runs/53197065018/job/164735408512)检出 `e314f57f089a96ecd9320839fcde6d9c2c8b5ac58ecc9e1ad3430fb8d1e46d9d`，Linux x86-64、Rust 1.99.0、Python 3.14.4。普通版与静态 ORC 版各通过 272 项，各独立读回 195 份原生镜像。按案例逐一比较，两套镜像均相同。[原始摘要](../experiments/stage196/reserve/policy/evidence/53197065018/summary.json) · [完整原件](../experiments/stage196/reserve/policy/evidence/53197065018/paired.tar.xz)

[原登记](../experiments/stage196/reserve/policy/README.md) `cf0cd5e8`，原件 `4a8d7232615f86818b7031b66689aa549529e3d9a04a937db5b01a778a19cc4a`。Xumi 0.1.0-alpha.1 的[冻结点](stage-196-freeze.md#九档工程再次冻结)为 `9f16e7eb1901a6826a808f753ea971db57f4e80c436a05d2d6306ac09f725f31`。`befc6d4e` 将原件直接并入冻结修订。[第二批原工程](stage-196-fresh.md)的重放单列。

## 业务行为与物理依据

[线阵检测头](../experiments/stage196/reserve/policy/fleck/README.md)每个上升沿采一个点。下游在下降沿检查开窗，只有连续两点为黑才应读到 1；另一路输出前一点的原样回波。孤点会留下回波，但不应开窗。事件输入包含停在高电平时的扰动。无复位，首次采样前两位状态均未知，不能以全零起始。

[自建 Sedge 数字器件](../experiments/stage196/reserve/policy/fleck/copper/device.toml)在封存时已经写成 schema 2，直接用原文。采样路径固定为 cistern → well。每个可选站点都能看到两只寄存器；站点的输出再经五条可选跨接之一抵达引脚 2。站点和跨接争用同一池的并联驱动单元。五种站点乘五种跨接，独立枚举 25 个组合，不把九个优选点直接输入选择器。

[读回器](../experiments/stage196/reserve/policy/decode.py)另起进程，只取实际七字节镜像。先恢复使能位、导通关系和物理行，再按四种上电状态重放，并单独核对四种旧窗口与两种新点的全部组合。[逐项对账](../experiments/stage196/reserve/policy/delivery.py)随后检查网表、布局、种子、接脚、选档来源和约束。[独立排序](../experiments/stage196/reserve/policy/rank.py)分别计算五条数据路径的建立和保持、两只寄存器的高低脉宽，按受检端点取最差值核对。开窗只有 2000 ps 半周期，建立最紧的支路来自 cistern，保持最紧的支路来自 well。不能只追最长的一支。

## 实际交付的九种电路

原约束、两种构建和三个种子下，均留下 25 个候选，16 个被支配。下表按实际驱动单元用量排序，次选列引用首列编号，裕量为开窗输出的下降沿建立裕量。

| 编号 | 档位 | 站点 / 跨接 | 占用（共 50 份） | 裕量 ps | 次选 | 镜像（十六进制） |
| --- | --- | --- | ---: | ---: | ---: | --- |
| 0 | area-3 | peat / creek | 3 | 80 | 1 | `da 00 00 00 00 08 ff` |
| 1 | area-2 | peat / reach | 6 | 640 | 0 | `da 00 00 00 00 01 ff` |
| 2 | area-1 | marl / reach | 9 | 980 | 3 | `00 da 00 00 00 01 ff` |
| 3 | balanced-1 | marl / cut | 12 | 1160 | 4 | `00 da 00 00 00 10 ff` |
| 4 | balanced-2 | silt / cut | 15 | 1264 | 3 | `00 00 da 00 00 10 ff` |
| 5 | balanced-3 | silt / weir | 18 | 1344 | 4 | `00 00 da 00 00 04 ff` |
| 6 | timing-1 | sand / weir | 21 | 1414 | 5 | `00 00 00 da 00 04 ff` |
| 7 | timing-2 | sand / chute | 24 | 1454 | 6 | `00 00 00 da 00 02 ff` |
| 8 | timing-3 | chalk / chute | 27 | 1470 | 7 | `00 00 00 00 da 02 ff` |

全部原约束选档的站点尝试数为 26，入边尝试数为 185。原生报告 `layouts_exhaustive=false`。本题完整覆盖的证据是独立枚举的每个组合都能逐项对应到实际站点与逐网开关，不能推广为求解器对一般设计有穷尽保证。每个交付的 14 项独立计算按相同端点和沿归并为 12 项；例如均衡二级开窗建立、保持分别为 1264、2136 ps，最小绝对裕量却是两级寄存器之间的保持 28 ps。

## 选择、故障与恢复

**开发版诊断修正。** 原报告中的 `compact-swap` 已穷尽且没有一条合法线路。此前将它作为普通错误返回，选择器无法区分完整排除与搜索截断，导致上文的 `false`。按[实际搜索结果](../experiments/stage188/profile-order.md)分别记录后，当前回归仍检查原来每个候选，另要求已穷尽的空映射不清掉完备标记。此标记只针对交给求解器的映射，不保证综合器曾枚举全部分解。首次开题记录保持原值。

- **源行为。** 解释器和 ORC 分别核对原稿、撤回稿的 27 次事件。将邻接判断的与改为异或，第 5 行首次漏报：回波仍为 1，开窗应为 1 而得 0。测试清单的三配置矩阵均通过，展开电路未变。
- **工程选择。** 原根指定均衡二级，print 继承该值，preview、inspection 分别为面积一级、时序二级。显式覆盖后撤回回到时序二级；去掉全部选档声明的旧入口没有自动优化。未知、越级、重复参数均拒绝，未选配置也会查错。带锁临时改均衡一级报 `E_LOCK`。只改 inspection 的清单值后，旧锁定位到 `implementation / config / inspection`。重建锁，该项切到时序一级，其余三项不变；撤回恢复。
- **硬约束优先。** solid 外部最大预算从 100 增至 220 ps，编号 0 违例 40 ps，面积三级改选 1。1570 ps 仅余编号 8，裕量正好为零，九档同解。1571 ps 时九档均拒绝，见证为编号 8 的建立 −1 ps。若预算 1570 ps 且只剩 26 份资源，编号 8 放不下，剩余 24 个候选中最好也差 16 ps。
- **覆盖和容量。** 缺 tip4 的最小延迟时，所有经过该站的 5 个方案均被淘汰。单独将容量降至 26 份时，只有编号 8 放不下。两种改动都令时序三级改选 7。将寄存器保持要求从 7 改为 36 ps，第二级违例 1 ps，禁止交付。拒绝后在同一空发布目录恢复，原镜像逐字节复现。
- **镜像检错。** 在均衡二级的四份副本里分别翻真值位、切断寄存器间连线、同时导通两条跨接、将 cut 换成 reach。真值错在事件 9 误开窗，断路和重汇均由读回拒绝。最后一份行为完全正确，但同占 12 份资源的 marl / cut 只用 840 ps，错误的 silt / reach 要 916 ps，因此仍被检出。四份均撤回恢复。

## 复跑与原件

按[Actions 入口](../experiments/stage196/reserve/policy/README.md#开封后在-actions-验收)运行。原生实现仅挂载解包程序及运行库、必要输入、临时目录和交付目录。使用[生产清单](../experiments/stage196/reserve/policy/fleck/xumi.toml)建锁，另用仅增加测试行的[测试清单](../experiments/stage196/reserve/policy/fleck/checks.toml)跑源级矩阵。两个构建各跑种子 1、7、41，默认求解器和预算不变。此处的面积是驱动单元占用压力，时序限单个数字包络；不代表实片签核、上板或厂商速度对照。

## 为什么这次可以报告布局已穷尽

[Actions 53202113012](https://github.com/DreamZora/xumi/actions/runs/53202113012/job/164751420708) 的 [`1385929f` 公开回归](../experiments/stage196/reserve/policy/evidence/53202113012/summary.json)在两个构建和三个种子上都保留了 25 个实际解、26 次站点尝试、185 次入边尝试和相同首选。检查 `balanced-2` 的 `optimization.mapping_failures` 可知，引脚互换后的 `compact-swap` 没有可达位置。物理搜索已排除这组接法，故 `layouts_exhaustive=true`；不再把完整排除误报成预算截断。另一个[8,192 条路径的反例](../experiments/stage188/profile-order.md)仍报告未穷尽。后者在 [PIR 复验](https://github.com/DreamZora/xumi/actions/runs/53202121967/job/164751449140)实际截在 4,096 份布局。

同一[回归归档](../experiments/stage196/reserve/policy/evidence/53202113012/paired.tar.xz)还含前四个工程的摘要及原答卷复演。每套程序通过 123 + 344 + 316 + 266 + 272 = **1,321 项**，分别从 306 + 348 + 195 = **849 份交付镜像**重建行为。这是五个工程在不同种子、故障和恢复步骤中的交付次数，不能当作独立设计数。另复演 108 项冻结答卷与指定反例，无新增作答。

[Actions 53211741114](https://github.com/DreamZora/xumi/actions/runs/53211741114/job/164781932042) 在 [`304b2493`](../experiments/stage196/reserve/policy/evidence/53211741114/summary.json) 重放相同五个工程。两套程序各自仍通过 1,321 项，独立读回 849 份，跨构建无差异。原答卷与反例各 108 项无失败。[原件](../experiments/stage196/reserve/policy/evidence/53211741114/paired.tar.xz)包括扫描线两套交付、其余四工程摘要和答卷复演。同期[完整 Rust、两种 RTL、两级网表和 ORC](https://github.com/DreamZora/xumi/actions/runs/53211745518)与 [PIR 专项](https://github.com/DreamZora/xumi/actions/runs/53211737221)均通过。这次测到匿名表改号后的增量重绑，以及跨帧初值描述；不计入冻结时的独立题目。
