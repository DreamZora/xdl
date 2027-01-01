# GateMate：从厂家推荐套件到独立回读

**原包两窗 84 轮全部通过独立回放。两份设计的原生交付等待中位数都更短，但原包计数器用了更多 CPE，且时序质量尚未对齐，不能判定快过厂家。** 性能优化应先看 RAM 的放置布线，以及小电路每次都要承担的器件加载和建图；判断同等质量则应先补齐输入路径延时和时钟模型。

**厂家推荐的是公开发行的 OSS CAD Suite，未指定唯一日构建。** [Cologne Chip 工具链页](https://www.colognechip.com/programmable-logic/gatemate/toolchain/)和 [UG1002，2026 年 5 月版第 7 页](https://www.colognechip.com/docs/ug1002-toolchain-install-latest.pdf#page=7)均指向 YosysHQ。按[厂家快速上手](https://colognechip.com/programmable-logic/gatemate/gatemate-toolchain-quickstart/)，Verilog 输入启用 LUT 树、禁用 MUX8，使用 nextpnr-himbaechel 的 router2，gmpack 生成配置。指南中的 Yosys 版本输出是示例，并非版本锁。

[预登记](../experiments/stage197/quality/README.md)选择 [2027-01-01 的 Linux x64 套件](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2027-01-01)及其[公开资产元数据](https://api.github.com/repos/YosysHQ/oss-cad-suite-build/releases/tags/2027-01-01)。这一路保持原始工具和数据库；不继承[旧参考](stage-197.md)为适配回放而另外禁用加法器、MUX4 和乘法器的设置。旧参考的结果不计入新的配对。

## 两边如何用同一个预期检查

[运行器](../experiments/stage197/quality/run.sh)按两份原包 A/R 和原生 B 在同一台主机串行轮换。两边同用 CCGM1A1-FBGA324、原引脚、10 MHz 和 1、7、41 三个种子，交付 4 位使能计数器和 2,048 × 10 位掩码 RAM。板级烧写、电气与启动未测。

[镜像读取器](../experiments/stage197/quality/replay.py)从输出和 RAM 引脚向驱动端追溯，不借用生产方的布局与连线。原始连线和配置选择取自 [Peppercorn 1.15](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3463-L3614)，独立复算路径极性、相邻算术线、半树输入、触发器采样沿、RAM 实际半块及初值。使用[公开单元模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v)和独立测试台核对[计数器](../experiments/stage181/pulse_count_tb.v)与[存储](../experiments/stage181/masked_bank_tb.v)。恢复范围是实际使用的原语和连接；遇到无法核实的模式保留首错。

## 哪些结果可比较

两侧从原始 Xumi 到镜像、到独立回放后的等待直接计时。外部综合含 RTL 读取及映射文件写入，布局布线含芯片数据库、打包、时序和配置文本写盘。原生生产为一次完整 CLI；[分段探针](../experiments/stage197/quality/probe.rs)另进程使用同一 PIR 接口复算，以网表、布局、时序和镜像核对实际 CLI。探针成本不能直接与工具进程时间相除。

[判胜条件](studies/fabric-benchmark.md#怎样才叫快过厂家)还要求同等物理质量。两边采用相同的时钟约束不等于采用相同的时序模型。原生同域估计使用理想时钟；仍需可对齐的建立与保持、I/O、时钟偏斜、未约束路径和资源限制。当前只筛查新进程全量流程，每窗 7 组；九档策略校准、独立手写 RTL、常驻与增量、完整系统和正式判胜样本另验。

## 表内寄存包：与原包同轮复测

[仅换器件数据的实验](stage-197-trees.md)已使计数器从 29 个配置槽减少到 14 个。这项观察没有同机套件计时。现在按[追加预登记](../experiments/stage197/quality/README.md#追加预登记同窗比较表内寄存与原包)用 `target_scope=quality` 重新运行，保留原三臂及相对顺序，仅在计数器中轮换加入试用包 P。P 和 B 使用同一程序、不同器件数据；RAM 的原生臂仍用 B。两窗共 98 轮。

按同一扫描轮次、同一随机种子比较实际配置槽、开关数、镜像字节和等待，读取双方回放后的路径。P 的探针先从源码和器件数据完整重选，再复算所选方案，最后才读 CLI 产物核对。完整选择与单方案复算重叠，不累计耗时。用新包与 B 比较同域已知路径；对套件只确认是否处在同一配置槽预算内，仍须检查角、保持与 I/O 对齐才可判胜。下表只对应原包修订。

## 原包修复后复测：计时与质量分开看

[Actions 53181869091](https://github.com/DreamZora/xumi/actions/runs/53181869091) 的 `target_scope=quality`，受测提交 [`43051ffc`](https://github.com/DreamZora/xumi/tree/43051ffcd529a2b0762adc55377ea27983132b993e6634707b5b2936b585560f)。[运行环境](../experiments/stage197/evidence/53181869091/environment.json)为 Xumi 0.1.0-alpha.1 release，套件 Yosys 0.72+165（`890d93049`）、nextpnr 0.11.1-266（`4f840b1d`）。[宿主安装](../experiments/stage197/evidence/53181869091/packages.tsv)的 Yosys 0.52 模型用于独立验证，未代替套件综合。两窗依次绑定逻辑核 0、3，轮换两份独立解压的套件 A、R 和原生 B。

### 用户实际等待

下表为[逐轮实测](../experiments/stage197/evidence/53181869091/samples.jsonl)，单位秒。每格顺序均为 **A / R / B**，从 Xumi 源开始，外部计入 RTL 导出，原生计入隔离环境启动。每窗每项 7 组三臂，最近秩 P95 即最大值。

| 工程 | 窗 | 到镜像 P50 | 到独立回放完成 P50 | 到独立回放完成 P95 |
| --- | ---: | ---: | ---: | ---: |
| 计数器 | 1 | 2.055 / 1.989 / 1.295 | 2.753 / 2.677 / 2.016 | 2.891 / 2.876 / 2.141 |
| 计数器 | 2 | 1.900 / 2.053 / 1.292 | 2.597 / 2.740 / 1.997 | 3.031 / 2.992 / 2.105 |
| 掩码 RAM | 1 | 6.006 / 5.962 / 2.982 | 6.911 / 6.864 / 3.913 | 7.309 / 7.195 / 4.096 |
| 掩码 RAM | 2 | 5.615 / 5.404 / 2.720 | 6.510 / 6.311 / 3.632 | 7.410 / 7.444 / 4.120 |

按同轮实际等待分别算 A−B 和 R−B，再取各窗中位数。到独立回放完成，计数器的四个差值在 0.622～0.732 秒之间，RAM 在 2.817～2.984 秒之间。

### 分段成本指向哪里

[各段 P50](../experiments/stage197/evidence/53181869091/summary.json)，单位 ms。前三个数值列依次给出 A / R 的独立工具进程时间；后三列只列 B 的独立复算探针。各列时间边界不同，不相加还原整程，也不跨列相除。

| 工程与窗 | 套件综合 | 套件布局布线含时序 | gmpack | 原生读器件、建图与索引 | 原生放置布线 | 原生编码写盘 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 计数器 1 | 137 / 136 | 1,911 / 1,845 | 5.47 / 5.46 | 598 | 579 | 2.17 |
| 计数器 2 | 137 / 138 | 1,758 / 1,912 | 5.42 / 5.41 | 592 | 577 | 2.17 |
| 掩码 RAM 1 | 594 / 598 | 5,386 / 5,325 | 25.89 / 25.96 | 599 | 2,155 | 2.37 |
| 掩码 RAM 2 | 575 / 563 | 5,012 / 4,814 | 25.70 / 25.51 | 593 | 1,987 | 2.35 |

两种负载的原生器件准备都接近 0.6 秒：[同一份器件数据](../experiments/stage197/evidence/53181869091/devices.jsonl)含 7,003,384 条有向开关。计数器中，这项成本与放置布线相当。RAM 则应优先减少放置布线的工作量：逐轮用该段除以探针七段耗时之和，两窗中位数为 77.4% 和 76.4%。原生映射只计已展开设计到内存中的器件单元，P50 为计数器 0.085～0.089 ms、RAM 0.375～0.380 ms；不含工具启动、RTL 解析或网表写盘，不能与 Yosys 直接比较。

### 相同预期通过，端点和资源仍有区别

每轮均从最终镜像恢复实际连线、逻辑、时钟和存储。计数器每份 24 拍，RAM 每份 4,125 拍，包含全部 2,048 字、13 次有效写及 30 个有效写入位。三臂[交换低两位](../experiments/stage197/evidence/53181869091/faults.json)均在第 1 号更新检出“应为 1，实际为 2”，恢复后通过；损坏帧被 CRC 拒绝。[缺样本、失败、借用布线、关闭时序驱动](../experiments/stage197/evidence/53181869091/rejected.json)四类坏记录均被拒绝。

以下按种子 **1 / 7 / 41** 列出[镜像及原始报告](../experiments/stage197/evidence/53181869091/products.tar.gz)中的结果。A、R 同种子镜像逐字节相同，表中合列。CPE 计数按解码文本中具有非零 `CPE1.`～`CPE4.` 字段的不同「块坐标、槽号」去重，包含透传和桥接；不把它当作逻辑 LUT 数或所有资源的总面积。

| 工程 | 套件配置 CPE 数 | 原生配置 CPE 数 | 套件同域关键路径 ns | 原生理想时钟同域最长路径 ns |
| --- | ---: | ---: | ---: | ---: |
| 计数器 | 14 / 15 / 15 | 29 / 29 / 29 | 6.407 / 6.223 / 6.713 | 23.581 / 20.167 / 19.278 |
| 掩码 RAM | 77 / 71 / 70 | 77 / 77 / 77 | 4.696 / 5.029 / 5.038 | 14.849 / 14.334 / 15.274 |

- **计数器**：双方均为 7 个引脚、4 个触发器。套件将 4 个 `CC_ADDF` 装入 2 个 `CPE_ADDF2`；原生为 21 个逻辑 LUT，未利用同类专用进位。要缩小配置槽差距，应优先复核进位映射与寄存器打包。
- **RAM**：双方均为 55 个引脚、11 个触发器、一块 20 Kbit RAM。套件将 `A_DO` 从 10 位调整到 20 位，实际读写由回放在原语边界逐沿检查。两侧 CPE 数只在种子 1 相同。
- **时序**：nextpnr 的详细报告按物理单元和引脚去重，有 4 / 44 个上升沿捕获端点，其中 RAM 工程含 11 个 FF 输入和 33 个存储输入。原生按单元与输入脚去重也有 4 / 44 个数据端点，但能估算的同域路径为 4 / 11 条，另有 8 / 49 条从输入出发的路径缺延时、4 / 20 条输出路径无约束。端点数与同域路径数口径不同；即使已知路径均在 100 ns 内，仍不能签核全部端点，更不能据两种模型的差值断言器件实际频差。

## 首次运行：独立读回漏了边缘选择器

[运行 53179155572](https://github.com/DreamZora/xumi/actions/runs/53179155572)，受测 [`7ecc6964`](https://github.com/DreamZora/xumi/tree/7ecc696481a4ee67366abedc12fc72d2a3db3a110e67de41b397809c92d26a64)，实际套件为 [Yosys 0.72+165 与 nextpnr 0.11.1-266-g4f840b1d](../experiments/stage197/evidence/53179155572/environment.json)。[两窗 84 轮](../experiments/stage197/evidence/53179155572/samples.jsonl)中，计数器三臂 42 轮及原生 RAM 14 轮通过；外部 RAM 28 轮均已写出镜像，独立读回在 [`(101, 1, CPE.PINY1)` 找不到驱动](../experiments/stage197/evidence/53179155572/failed-masked_bank-A-1/decode-error.log)。保留失败及三种子 A 臂的实际镜像，不将已生成的文件计作合格交付。

[内部邻接](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3922-L3930)只会连接阵列内的前一个 CPE，第一行的上游则是[底边选择器](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L4158-L4189)。首份镜像在配置块 (51,1) 置 `CPE1.C_I3`，应沿 PINY1 继续检查 (51,0) 的 `BES1.P_PINY1` 与前列选择，而不能把缺少相邻 CPE 解释为输入悬空。

修复判据：用上述三个 RAM 镜像，不提供布线图、映射网表或配置文本，独立追到边缘选择器，核对全部 4,125 拍和真实 RAM 写沿。删掉该边缘选择器的有效输入后必须定位到驱动缺项，复原后回放应继续通过。单独复查这些镜像不能补算首轮计时或替代新修订两窗。

**修复结果。** `43051ffc` 的读取器从 Peppercorn 载入边缘连接，[三个原始失败镜像](../experiments/stage197/evidence/53181869091/edge.json)都经 `(101,-2,BES.CPE_PINY1)` 恢复并通过 4,125 拍。按种子 1、7、41，删除实际使用的 `BES1.PINY1_SEL` 后分别定位到横坐标 91、101、99 的无源输入，恢复字段后重新选中原驱动。新两窗同种子 A 臂镜像与首轮原件相同，证据支持故障来自读取器，首轮失败仍保留。
