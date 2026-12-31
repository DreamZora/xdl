# XDL 与 Chisel、SpinalHDL、Veryl：从一次修改到可信的硬件结果

**2026-12-30。** 如果工作以频繁改参、定位行为变化和交叉验证输出为主，我会选 XDL。需要用现成的总线组件搭建多主系统，优先看 SpinalHDL；需要用宿主语言组合生成策略和已有 SoC 工程，优先看 Chisel；要把可改参数的 SystemVerilog 模块交给下游，Veryl 在这次实测中最直接。

- **等待时间**：9 位乘加改参，XDL 常驻生成 SV 的中位数为 0.248 ms，连同共同测试台是 8.966 ms。后者比 Chisel、SpinalHDL 常驻和 Veryl 重启 CLI 分别少等 58%、38%、43%。换成两时钟记录器，优势仍在，比例不同。
- **能否改对**：标志位放反时端口位宽不变，四种工具都生成了错误电路。XDL 可以从第 4 拍的错误输出追到第 2 拍的错误采样。让异步 FIFO 直接传记录，还能消除接收端手写位号的风险。
- **硬件代价**：新题四种写法的综合规模相同。五路仲裁改用 XDL 正式库，触发器位数从 10 降到 5、打包逻辑单元从 34 降到 33，但最慢内部建立路径仍长于两份 Scala 实现。

## 版本和对照范围

| 参测语言 | 实际版本与入口 |
| --- | --- |
| XDL | **1.0.1 开发版**，普通 release 程序和静态 ORC 程序均由 `abe0b15f4e06a9ac06ed5ca0c9d0f22a95d402ca5fa27b9e0078428232510d00` 构建。全部计时用普通版；新题另验静态 ORC。不是同版本号的私有发行包 |
| [Chisel](../experiments/stage94/chisel/README.md) | 7.17.0，Scala 2.13.18 与对应插件，CIRCT firtool 1.162.0；ChiselSim 7.17.0 + Verilator 5.048 |
| [SpinalHDL](../experiments/stage94/spinal/README.md) | 1.15.1，Scala 2.13.12，IDSL 插件及 SpinalSim 1.15.1；生成器报告 `29acb00d94a438b959655fc7db981ac734c2d27c` |
| [Veryl](../experiments/stage94/veryl/README.md) | 0.23.0，`4ed7171`，`veryl build` 与 `veryl test --backend interpret --4state` |

本轮起始仓库为 `df1f2560a1bbabcd2339f9bd3cc4c3d9765f8bb83ce00a5783528de6637ac055`；与上述编译器修订之间，`src/`、构建文件、标准库和两套旧题均无变化。六题按原协议传入 `728c782bea974c463f9dd6f922331a5426446f8a19ad6d04d7c2524ed38f575f` 的历史库根，**只作输入**；新库对照使用当前 `stdlib/`。外部语言沿用原题版本，以免把换版与换题混在一起。

环境：Linux x86-64，Ryzen 9 7945HX，Temurin JDK 21.0.12.1+1，Python 3.14.4 仅编排对照，Icarus Verilog 12.0，Yosys 0.52（`fee39a3`），nextpnr-ice40 0.9-3。SystemVerilog 是共同输出，用 `-g2012`；Verilog 用 `-g2005`。下文先报告实测，再单列源码与文档分析。

## 新题：增减采样级数，同时改变标志位位置

[题面](../experiments/hdl_history/README.md)固定后，要求每种语言各用一个可综合实现。每个时钟上升沿，复位和清空优先于使能；暂停时保留状态，采样时即使 `valid=0` 也保留数据。原来的一级电路用 `EXTRA=0` 表达，新增级数不改变引脚。独立模型只保留接受过的采样，不模拟寄存器移位。

| 实现 | 改动集中在哪里 | 导出的 SV |
| --- | --- | --- |
| [XDL](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/hdl_history/Trial.xdl) | `pos`、`nat`、`bool` 区分位宽、额外级数和布局；生成零次或多次，用 `array_collect` 组成下一状态 | 按配置展开，`mix` 是 42 位 `slots`，寄存器、拼接、驱动都带源行列 |
| [Chisel](../experiments/hdl_history/chisel/Trial.scala) | 一个 `if` 决定布局，`ShiftRegister` 直接接受深度、复位值和使能，最接近这道题的操作 | 按配置展开，三级各 14 位，保留 Scala 行列 |
| [SpinalHDL](../experiments/hdl_history/spinal/Trial.scala) | `ClockDomain` 组合复位和清空，`foldLeft` 逐级应用 `RegNextWhen` | 按配置展开，寄存器名随链长重复 `regNextWhen` |
| [Veryl](../experiments/hdl_history/veryl/history.veryl) | 参数化数组、`always_ff` 与循环；移动标志只改拼接，复位和清空各写一次清零循环 | 保留 `W`、`EXTRA`、`TAG_MSB` 和数组，交付后可由 SV 调用方改参 |

这份 [XDL 延时组件](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/stdlib/std/delay.xdl)在无效拍把输出数据清零，不能直接把题目的 `valid` 接到它的 `valid_in`。显式实现既保留无效拍数据，也不引入额外的有效位。XDL 的 [`nat` 和 `bool`](stage-158-params.md) 已经免去“数量加一、开关用整数编码”的约定；本轮 `W=0`、`EXTRA=-1`、`TAG_MSB=1` 均报 `E_PARAM`，未生成 SV。没有用这三条 XDL 命令评价其他语言的参数诊断。

### 同样大小的电路，仍然可能是错的

[16 组逐项结果](measurements/hdl-2026-12-30/history.csv)：每档 257 拍，首次复位前不判值，共 513 个观察点。四种语言的正确 SV 及通用网表均通过，XDL 的解释器、ORC、Verilog、两级 RTLIL 和相应网表也通过。综合采用 Yosys `synth -flatten -noabc`，各档均为下表所列的触发器位数加一个组合单元。

| W / EXTRA / 标志位置 | 触发器位数 | 反转源码布局条件，首次输出错误 | 测试台错接 `flush & en` |
| --- | ---: | --- | --- |
| 8 / 0 / 高位 | 9 | 第 2 拍，256 → 1 | 第 5 拍 |
| 13 / 2 / 低位 | 42 | 第 4 拍，1 → 8192 | 第 5 拍 |
| 65 / 1 / 高位 | 132 | 第 3 拍，2⁶⁵ → 1 | 第 5 拍 |
| 1 / 0 / 低位 | 2 | 第 2 拍，1 → 2 | 第 5 拍 |

两个故障分别注入，位置均从第 1 拍开始数，四份实现的首差一致。反转条件后仍是合法的硬件，编译器不知道布局意图。**若测试只看宽度、面积或只在使能时清空，就会漏掉真正的问题。**

在 `mix` 上，`xdl diff --state slots` 显示第 2 拍寄存器已经写错，输出到第 4 拍才暴露。沿着第 4 拍 `frame` 的位 13 反查三拍，`xdl trace` 在正确版找到[第 11 行](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/hdl_history/Trial.xdl#L11)的 `data`，错版则经过第 9 行取到 `valid`。这条路径能说明错值来自哪里；哪种布局正确仍由独立题面决定。

另用 Veryl 生成的 `base.sv`，只在 SV 实例处覆盖三项参数，重放 `mix` 的 513 个观察点，逐个等于已验收的 `mix.sv`。本题中另外三份导出已经是具体宽度。若客户只能拿到 RTL，这个差异比多等几毫秒更重要。

## 改完一次要等多久

串行交错计时，轮换起始语言，绑定逻辑核 10、12（两个物理核），工具并行度限制为 2。未独占机器，一分钟负载约 2.25～3.65。依赖已在本地，不清系统页缓存。单位均为毫秒，双数值为 **P50 / P95**，P95 取升序第 ⌈0.95n⌉ 项。每次成功都重新生成 SV、用 Icarus 编译、再用 vvp 核对独立预期。计时不含阅读、编写和布局布线。

### 9 位乘加：冷构建和错误恢复

[第一窗口](measurements/hdl-2026-12-30/edits.csv)各项 7 次，P95 即最大值。每次从原文准备指定改动，Scala 从空类目录编译并启动新 JVM。XDL、Veryl 启动新进程。除诊断行外均计到 256 步回放通过。

| 操作 | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 全新构建 | 10.869 / 14.969 | 2529.648 / 2748.379 | 2439.354 / 2553.279 | 16.052 / 17.709 |
| 交换乘数 | 10.587 / 11.656 | 2535.706 / 2643.683 | 2425.987 / 2624.020 | 16.298 / 17.904 |
| 端口改名并同步测试台 | 10.807 / 12.716 | 2547.176 / 2623.971 | 2554.429 / 2734.664 | 16.117 / 17.450 |
| 未定义引用首次诊断 | 3.526 / 3.833 | 1238.122 / 1362.106 | 1198.863 / 1261.666 | 7.889 / 8.293 |
| 恢复原文 | 10.916 / 11.544 | 2552.429 / 2675.535 | 2488.262 / 2598.650 | 16.519 / 17.846 |

诊断计到首次读到含 `missing_input` 的错误行，另查非零退出和无新 SV。冷构建包含 Scala 编译和启动成本，不能代表开发者使用常驻 JVM 或 IDE 时的等待。

### 常驻改参：生成很快，后面的检查更贵

[第二窗口](measurements/hdl-2026-12-30/warm.csv)共 1,015 条。每入口先单列 1 次 9 位请求，再交替做 101 对 5 位和 9 位请求，两档的右移量和流水深度分别为 2/1 和 4/2。Scala 复用预编译类和 JVM，Chisel 每次仍调用 firtool；XDL V1 用同一进程接收完整请求，XDL CLI 和 Veryl 每次重启。**没有测 Veryl 常驻、Scala 增量源码编译或 IDE。**

| 入口 | 首次验完，单次 | 热 5 位验完 | 热 9 位验完 | 热 9 位只生成 SV | 生成峰值 MiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| XDL 常驻 | 8.931 | 8.628 / 10.934 | 8.966 / 10.157 | 0.248 / 0.294 | 8.14 |
| XDL CLI | 11.625 | 9.944 / 11.484 | 10.354 / 11.988 | 1.766 / 2.139 | 7.50 |
| Chisel 常驻 | 476.660 | 21.131 / 25.760 | 21.410 / 25.812 | 12.395 / 15.935 | 168.23 |
| SpinalHDL 常驻 | 554.512 | 13.645 / 20.544 | 14.394 / 19.269 | 4.654 / 9.104 | 182.26 |
| Veryl CLI | 15.491 | 15.627 / 18.817 | 15.732 / 18.142 | 7.402 / 8.190 | 24.08 |

- 常驻进程在首请求前已启动。203 对 XDL 产物逐字节相同，V1 每次都重建 `Trial`，没有复用已展开的顶层。RSS 是生成进程高水位，常驻进程从启动起累计，不累加子进程，也不计后续仿真器。
- 逐次用 `checked_us - generate_us` 计算，9 位 XDL 常驻在 SV 写出后还要等 **8.708 ms**（中位数）。即使生成免费，也省不掉这部分。第一窗口另有四入口改参，9 位验完中位数依次为 XDL CLI 10.597、Chisel 20.787、SpinalHDL 13.682、Veryl 15.812，排序一致。

### 换成两时钟记录器，排序会变吗？

[参数化副本](../experiments/stage136/warm.py)从四份冻结的升级稿派生，XDL 用原稿而非后述类型化改写。每次重放 3,120 步。各入口先请求一次 6 位标签，再交错 11 对 5→6 位；[原始 115 个请求](measurements/hdl-2026-12-30/recorder.csv)。热数据的 P95 是各组最大值。

| 入口 | 首次 6 位验完，单次 | 热 5 位验完 | 热 6 位验完 | 热 6 位只生成 SV |
| --- | ---: | ---: | ---: | ---: |
| XDL 常驻 | 26.281 | 25.250 / 27.792 | 25.249 / 27.653 | 0.351 / 0.414 |
| XDL CLI | 27.392 | 26.023 / 26.739 | 26.396 / 27.048 | 1.439 / 1.719 |
| Chisel 常驻 | 518.438 | 50.625 / 61.099 | 51.139 / 60.917 | 26.490 / 37.663 |
| SpinalHDL 常驻 | 604.197 | 46.752 / 62.578 | 44.058 / 60.097 | 16.280 / 33.860 |
| Veryl CLI | 34.993 | 36.101 / 37.910 | 35.927 / 36.977 | 11.714 / 12.212 |

XDL 常驻仍最快，Veryl CLI 在这里快于两个常驻 JVM。XDL 常驻比重启 CLI 少等 1.147 ms，约 4.3%；11 次样本中常驻的尾部等待反而更长。若任务是单次完整回放，直接用 CLI 很合理。物理实验并行运行时顺带记录的 `cold_ms` 单样本不用于排名。

## 六类电路：功能相同，面积和时序没有统一赢家

按[公共题面](../experiments/stage94/README.md)重建全部 48 份设计。每种语言每条共同路径均核对 **4,462 步**：SV、通用综合、HX8K 映射数字模型分别通过，各 11 组引脚注错均在预期位置暴露并恢复。[本轮完整结果与已存 JSON 逐项相同](measurements/stage-94/baseline.json)，包括每个种子的内部路径、容量失败和故障首差，因此复用同一原始表。引脚注错验证测试台能发现故障，不计作语言静态诊断。

| 同一行为合同 | 每语言步数 | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: | ---: |
| FIFO：8×2、17×3、17×3 可满槽替换 | 768 | 35 / 80 / 80 | 35 / 80 / 80 | 36 / 82 / 82 | 35 / 81 / 81 |
| 补码乘加：5 位一级、9 位两级 | 512 | 81 / 243 | 81 / 243 | 81 / 243 | 81 / 246 |
| 轮询仲裁：2 路、5 路 | 512 | 13 / 34 | 12 / 38 | 13 / 46 | 16 / 43 |
| 双时钟事件桥：两套日历 | 1,536 | 23 | 21 | 29 | 23 |
| 矩阵：4×4、3×5（仅映射 LUT4） | 334 | 673 / 614 | 673 / 614 | 673 / 614 | 673 / 615 |
| 外设地址窗：2、3 端点 | 800 | 58 / 86 | 55 / 88 | 56 / 86 | 57 / 81 |

除矩阵外，表内为 HX8K-CT256 布线后的逻辑单元数（LC，种子 1），斜线按配置顺序。串接同一 RV32I 核的[固件联调](../experiments/stage94/cpu/README.md)另验 89 和 123 个样本，检查等待、读清、中断和写回，只改变端点，并非四份独立 CPU。

- 布线按 50 MHz、种子 1/7/41、不固定引脚。144 次中 120 次完成；矩阵引脚需求为 288 和 268，另 24 次均超过 SB_IO 容量。不能把它们算作时序失败或通过。一级乘加和两档总线没有报告同域寄存器间周期，不能把空记录当作零延迟。
- 除相同后端外，分别用 XDL 解释器、Veryl 四态解释器、[ChiselSim 与 SpinalSim](measurements/hdl-2026-12-30/scala-sim.txt)跑完各 12 档。SpinalSim 接 Icarus，12 份设计与共同后端输入逐字节相同。XDL 另验 Verilog、字级和门级 RTLIL 及其通用网表。仿真器的执行模型不同，本轮不排名纯仿真吞吐或未知值传播。

### 把 XDL 的旧手写逻辑换成今天的正式库

当前 `xdl catalog check --std --library-root stdlib` 核对到 [7 个库、39 个公开模块](../stdlib/README.md)。只用旧稿衡量现在的复用成本会漏掉实质变化。按相同引脚另接 [`stream.arbitrate` 和 `stream.fifo`](../experiments/hdl_stream/README.md)，每档通过 256 步独立预期、原版与库版沿前沿后对比、SV、通用和器件网表回放。[库版记录](measurements/hdl-2026-12-30/stream.json)如下，表内均为原版 → 库版。

| 电路 | FF 位 | LUT4 | LC | 三种子最慢内部建立路径 ns |
| --- | ---: | ---: | ---: | ---: |
| 两路仲裁 | 4 → 2 | 8 → 5 | 13 → 7 | 3.465 → 4.127 |
| 五路仲裁 | 10 → 5 | 23 → 28 | 34 → 33 | 11.869 → 10.539 |
| 17 位三级满槽替换 FIFO | 53 → 53 | 78 → 78 | 80 → 80 | 6.931 → 7.197 |

[原仲裁](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage94/xdl/arb.xdl)分别保存跳过掩码和被锁定的请求；[库版](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/stdlib/std/stream/arbitrate.xdl)用一个优先掩码表示受阻保持或交付后轮转。此题只观察 grant，未用的载荷通路会被消去。五路库版打包后略小，但内部最慢路径 10.539 ns 仍长于 Chisel 的 8.859 和 SpinalHDL 的 8.320，短于 Veryl 的 11.680。两路反而出现面积更小、路径更长的取舍。三种子和自由引脚不足以断言普遍优劣。

## 两时钟记录器：增加字段后，哪里最容易出错？

从 8 位数据扩为 16 位记录，新增 6 位标签、错误与尾标。四种语言各跑改前和改后，[共同轨迹](measurements/hdl-2026-12-30/dual-clock.json)均为 3,120 步，接受 538、交付 498、复位取消 40 笔。七个槽各多 8 位，四份实现都只增加 56 位触发器。升级稿均通过七项引脚故障和恢复检查。

| 故障 | XDL | Chisel | SpinalHDL | Veryl |
| --- | --- | --- | --- | --- |
| 读不存在的字段 | `E_FIELD` | Scala 成员错误 | Scala 成员错误 | `unknown_member` |
| 只漏接 A 的 `last` | 构造时报缺字段 | 回放第 45 步沿后出错 | 展开时报寄存器未赋值 | 回放第 45 步沿后出错 |

第 45 步从零起计，`last` 应为 1，实为 0。[注错方式](../experiments/stage136/faults.py)并不完全相同：两份 Scala 稿本来整条连接，必须先拆成逐字段赋值才会遗漏。这里能比较具体错稿何时暴露，不能推断哪门语言更容易写错。

**XDL 最值得采用的变化是让 FIFO 直接传记录。** 本次又把 `error` 和 `last` 两个同宽字段的声明对调。[手切位号版](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage136/xdl/after/Trial.xdl)仍能编译，原生事件 40 首次出错；[类型化版](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage136/xdl/typed/Trial.xdl)在重排后通过 6,240 个事件及 3,120 步 SV。旧的内部探针布局被 `memory --check` 判为不匹配，传入裸位串或另一同宽记录则在生成前拒绝。[重排与回退记录](measurements/hdl-2026-12-30/typed.json)

| 升级后 | FF 位 | LUT4 | LC | 全局缓冲 | 源域 / 目的域最慢内部建立路径 ns |
| --- | ---: | ---: | ---: | ---: | ---: |
| XDL 原稿 | 140 | 113 | 195 | 8 | 7.656 / 6.830 |
| XDL 类型化 | 140 | 113 | 195 | 8 | 7.033 / 7.014 |
| Chisel | 138 | 98 | 196 | 7 | 7.965 / 5.317 |
| SpinalHDL | 138 | 117 | 220 | 6 | 7.487 / 7.418 |
| Veryl | 138 | 100 | 203 | 7 | 8.188 / 6.851 |

XDL 多出的两位来自[异步 FIFO 指针编码](stage-136-compare.md)，不是记录字段。类型化并没有增加资源，但两份 XDL 都占满 8 个全局缓冲。这里固定引脚、统一 `--placer sa`、两域各 50 MHz、种子 1/7/41。取各域最慢值，种子 41 另验布线网表、打包后解码的位流各 3,120 步。内部建立估计均小于 20 ns；没有覆盖保持、外部 I/O 时序、亚稳态或实板签核。

## 仍有实质差距的地方

以下是对发行源码和现有 XDL 工程的判断，不是另一轮性能测量。库、语言和外部生态分开看。

**Chisel：组合生成策略的能力。** [`DecoupledIO.map`](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/main/scala/chisel3/util/Decoupled.scala#L10-L31) 接收载荷变换函数，沿用握手；[`LockUntilReleaseRRArbiter`](https://github.com/chipsalliance/chisel/blob/v7.17.0/src/main/scala/chisel3/util/Arbiter.scala#L49-L79) 可在交付后保持来源直到释放。更大规模的 [TileLink 互连](https://github.com/chipsalliance/rocket-chip/blob/052ab7b5bfc43d21022399bdb3561874286a3eaa/src/main/scala/tilelink/Xbar.scala#L32-L84)属于 Rocket Chip 生态，不是 Chisel 标准库。XDL 已有[局部数值泛型和数组变换](stage-145.md)及不透明类型载荷；用普通模块可以传递任意记录，但跨模块复用变换策略通常还要显式组织实例与连接。没有必要为了追平 Scala 而开放全局声明。

**SpinalHDL：互连、换钟与验证可以用同一套配置组织。** [1.15.1 发行源码](https://repo.maven.apache.org/maven2/com/github/spinalhdl/spinalhdl-lib_2.13/1.15.1/spinalhdl-lib_2.13-1.15.1-sources.jar)的 `spinal/lib/Stream.scala` 将轮转与整包锁定分开，支持指定两端时钟的队列。`bus/amba4/axi/` 中的 `Axi4Crossbar.scala`、`Axi4CC.scala` 和 `sim/Agent.scala` 分别处理窗口与可达集、五通道换钟、主从代理与监测。另见官方 [Stream](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/stream.html) 和 [AXI4](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/Bus/amba4/axi4.html) 说明。XDL 的[双主双窗 AXI4-Lite、独立突发目标、AHB-Lite 到 APB 桥](stage-151.md)是几个能跑的可选工程，不能相加当成通用多主、多 ID、异步互连。

**Veryl：既有 SV 工程的接入和交付。** 除了实测的参数保留，Veryl 可以通过 [`$sv::`](https://doc.veryl-lang.org/book/05_language_reference/10_systemverilog_interoperation.html) 引用外部符号，存在性由下游检查；[标准异步 FIFO](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/std/veryl/src/async_fifo/async_fifo.veryl) 把同步器实现作为模块参数。其[域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)和[原生仿真后端](https://github.com/veryl-lang/veryl/blob/v0.23.0/crates/veryl/src/lib.rs#L239-L258)也值得对照。XDL 的 [`rtl_ip`](stage-133.md)按叶实例核对接口并回放，[`wiring`](stage-150.md)可以检查来源、容量和交付延迟，但这不能替代保留 SV 参数、接口与第三方类型的交付方式。

**XDL：修改前后可以用同一套硬件对象检查。** 新题实测了 `diff`、`trace`，双时钟题实测了内部布局合同。另有[按实例预览未保存改动](stage-162.md)、[反馈式测试](stage-146.md)、[定向变异检查](stage-163.md)和[存储实现选择](stage-149.md)。对外提交验证逻辑又是另一件事：[XDL 验证 IR](stage-127.md)独立于硬件，不能把本机 `--verify` 通过说成导出的 RTL 自动带有监测器；Chisel 的[验证层](https://github.com/chipsalliance/chisel/blob/v7.17.0/docs/src/explanations/layers.md#L171-L249)能让 SV 工程按文件或宏启用相应逻辑。

[技能试验](xumi-skill-edits.md)只比较 XDL 内部的不同指导方式。本轮公开题重放和新题实现没有按相同模型、文档权限、时间预算和隐藏题随机交错独立作答。不能依据毫秒数给 AI 首稿正确率、总修改时间或人工效率排名。

## 下一步最值得做的三次修改

1. **先改真实互连。** 给双主双窗工程加第三个目标，只允许第二个主机访问，并把该目标独立换钟。要求一份配置驱动连接与监测，另外用独立模型查越权写、回压、复位遗漏和重复副作用。比较四种语言改了哪些地方、哪些错误能提前拒绝、候选硬件是否用尽全局资源。这比再做一个独立 AXI 从端更能暴露工程能力差距。
2. **再提取跨领域策略。** 让采样流和另一类分段数据复用整包仲裁，分别测首次受阻、包中空泡、尾拍受阻与真正交付。现有 `stream.arbitrate` 是逐项轮转，不能直接当作整包锁。先试普通库和显式结束条件，别给语言加专用协议关键字。
3. **让外部工程能复验交付物。** 用同一个下游 SV 测试台对照具体特化、可改参的交付包和可独立启用的检查逻辑。要求非法参数、字段布局漂移、失效映射都能定位。先明确哪些参数能在下游安全变化，再决定是否增加输出模式。

这三题都应分别记录从读题到首次验收的成本和工具本身的等待。新题显示常驻生成只占一次完整验证的小部分，优先减少漏检和重复修改，比继续压缩这几百微秒更有价值。

## 复现入口

本轮新题实现 `0b58340e`、当前库对照 `dd89b5f6`。按[六题](../experiments/stage94/README.md#复测完整矩阵)、[双钟](../experiments/stage136/README.md)和[新题](../experiments/hdl_history/README.md#复测)准备工具、历史输入及两个版本相同的构建。`x` 指向上述普通程序，`jit` 指向同修订的静态 ORC 程序。以下从仓库根顺序运行，先完成所有计时，再做物理和功能检查：

```sh
d=$(mktemp -d)
taskset -c 10,12 python3 -m experiments.stage94.measure "$d/edits" --compiler "$x"
taskset -c 10,12 python3 -m experiments.stage94.measure "$d/warm" --compiler "$x" --resident
taskset -c 10,12 python3 -m experiments.stage136.warm "$d/recorder" --compiler "$x"
python3 -m experiments.stage94.measure.summary "$d/edits/samples.csv"
python3 -m experiments.stage94.measure.summary "$d/warm/warm.csv"
python3 -m experiments.stage94 "$d/six" --compiler "$x"
python3 -m experiments.stage94.review "$d/six/report.json"
sh experiments/stage94/chisel/native/run.sh
python3 -m experiments.stage94.spinal.native
python3 -m experiments.stage136 "$d/system" --compiler "$x"
python3 -m experiments.stage136.typed "$d/typed" --compiler "$x"
python3 -m experiments.hdl_stream "$d/streams" --compiler "$x"
python3 -m experiments.hdl_history "$d/history" --compiler "$x" --orc "$jit"
```

[计时协议](../experiments/stage94/measure/README.md)说明如何解释 `generate_us` 和 `checked_us`；双钟 CSV 的第 0 轮是首次请求。不使用系统工具路径时，另按 [ChiselSim](stage-94-chiselsim.md) 和 [SpinalSim VPI](stage-94-spinalsim.md) 设置环境。

复查内部首差与 Veryl 的下游改参，接上面的输出目录运行：

```sh
h="$d/history"
for src in experiments/hdl_history/Trial.xdl "$h/xdl/mutant/Trial.xdl"; do
    "$x" trace "$src" -P W=13 -P EXTRA=2 -P TAG_MSB=false \
      --sim "$h/xdl/mix/stim.jsonl" --path frame --sample 4 --phase after --bit 13 --history 3
done
(
    cd "$h/veryl/mix" || exit 1
    sed 's/Trial dut(/Trial #(.W(13), .EXTRA(2), .TAG_MSB(0)) dut(/' bench.v > override.sv
    iverilog -g2012 -s bench -o override ../good/base.sv override.sv
    vvp override > changed.txt
    iverilog -g2012 -s bench -o compare dut.sv bench.v
    vvp compare > reference.txt
    cmp changed.txt reference.txt
)
```
