# XDL 与 Chisel、SpinalHDL、Veryl 的工程对照

**XDL 适合需要频繁改动、快速重放并从生成结果追到源码的工程。** 复评时优先处理三类可能通过编译的错误：补码结果丢失符号意图、数组布局容易写反、同宽端点容易接错。复杂载荷复用、流式组件和验证工具是下一组差距。详见[后续路线图](roadmap.md)。

2026-12-29，工作树基线 `f7af4f43`，编译器代码 `02b79c42`，默认 release 构建。常驻测量入口和样本见 `1872d0cb`。本文区分本次实测、相同输出的历史综合结果和语言文档中的能力。SystemVerilog 和 Amaranth 只作技术参照，不参加四语言计时。

**后续进展。** [第 104 至 112 阶段](roadmap.md#第-104-至-112-阶段)已加入有符号类型、接线与响应检查，并将标准库从 13 个组件扩充到 16 个。第 126 阶段扩充至 27 个，第 140 阶段增加[成组传输、跨域与无符号算术](../stdlib/README.md)，共 32 个。[第 136 阶段的迁移对照](stage-136-compare.md)在同一组双钟输入上复测了字段错接、冷启动、热改参与硬件结果。下文记录复评当时的版本，冷、热计时不外推到新程序。

第 143 阶段后的[宽数组更新对照](language-feedback.md#f74-独立的数组更新产生整宽中间值)新增了 128、512 和 520 位电路。相同的综合成本没有带来相同的仿真成本，[第 144 阶段](stage-144-perf.md)已解决逐项更新开销，[第 156 阶段](stage-156.md#合并后实际等待)在同一批合并程序上重测了首次和热回放。

## 从修改到验完电路

用[定点乘加](../experiments/stage94/README.md)比较从源码或参数准备好到拿到可检查结果的时间。5 位配置右移 2 位、流水 1 级；9 位配置右移 4 位、流水 2 级。每次成功请求都生成 SystemVerilog，再用同一个 Icarus 测试台检查 **256 步**，包括暂停时的数据与有效位。下表均为毫秒，按 **中位数 / P95** 列出。

### 冷启动与源码编辑

[第一组原始记录](measurements/hdl-review/edits.csv)含 952 条。前五项均为 9 位配置，各 7 轮，P95 是最大值。每次新启进程，Scala 先向空目录编译，再启动 JVM 展开；依赖已安装，不清系统页缓存。只有错误行计到首次包含 `missing_input` 的诊断，另查非零退出、没有新 SV 及修复后行为。

| 操作 | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 冷启动，全新构建 | 10.547 / 14.778 | 2602.278 / 2694.702 | 2469.705 / 2697.945 | 16.580 / 18.221 |
| 交换乘数 | 10.520 / 12.559 | 2657.070 / 2935.996 | 2540.503 / 2783.008 | 15.675 / 19.874 |
| 端口改名 | 10.521 / 11.683 | 2600.978 / 2857.515 | 2518.398 / 2684.567 | 15.952 / 17.166 |
| 未定义引用首次诊断 | 3.288 / 4.247 | 1241.710 / 1312.097 | 1188.292 / 1266.538 | 7.867 / 8.864 |
| 撤销错误 | 10.776 / 12.020 | 2583.598 / 2830.873 | 2493.971 / 2662.683 | 16.842 / 19.160 |

第一组还沿用[第 94 阶段方法](stage-94.md#机械修改的等待时间)改参，各档 101 轮。Scala 复用 JVM，XDL 和 Veryl 每次新启 CLI。**这组数据里没有常驻的 XDL。** 峰值取生成进程的最大常驻内存，JVM 取进程启动以来的高水位，不累加子进程，也不含后续仿真器。

| 改回 9 位 | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 完整等待，ms | 10.387 / 10.988 | 20.984 / 26.738 | 13.845 / 19.384 | 15.901 / 18.669 |
| 仅生成 SV，ms | 1.680 / 1.939 | 12.052 / 16.552 | 4.210 / 9.922 | 7.326 / 8.427 |
| 生成阶段峰值，KiB | 5,892 | 172,984 | 189,288 | 24,648 |

### 热启动与重复调用 CLI

[第二组原始记录](measurements/hdl-review/warm.csv)在同一个窗口轮换五种入口。先各跑一次 9 位请求，再交替切换 5 位和 9 位，各 101 轮，P95 取第 96 小值。前面三行保持生成进程常驻，后两行是重启 CLI 的对照。每次都重新编译、运行测试台。首请求单列，未混入改参分位数。

| 生成入口 | 首请求，单次 | 改到 5 位，验完 | 改到 9 位，验完 | 改到 9 位，仅生成 SV |
| --- | ---: | ---: | ---: | ---: |
| XDL 常驻 V1 | 8.704 | 8.294 / 8.786 | 8.696 / 9.126 | 0.206 / 0.262 |
| Chisel 常驻 JVM | 442.504 | 19.847 / 26.385 | 20.005 / 25.822 | 11.470 / 17.332 |
| SpinalHDL 常驻 JVM | 500.191 | 13.179 / 18.547 | 13.461 / 19.190 | 4.537 / 9.683 |
| XDL 新 CLI | 11.440 | 9.471 / 10.444 | 9.843 / 10.294 | 1.505 / 1.691 |
| Veryl 新 CLI | 15.983 | 15.064 / 16.141 | 15.233 / 16.043 | 7.082 / 7.585 |

- Scala 预编译后复用类和 JVM，Chisel 每次仍调用 firtool。XDL 用 `--session-v1`，含读回复和写出 SV 的时间。交替改参使顶层 `Trial` 每次都重建，203 次回复均未复用该特化；每次生成的 SV 都与同轮 CLI 逐字节相同。Veryl 0.23.0 本次用 `veryl build`，不列作常驻进程。
- **热改参更能反映反复调设计的等待。** 在 9 位题上，常驻 SpinalHDL 与 XDL 的完整等待中位数相差 4.765 ms。XDL 从同窗新 CLI 换成常驻会话只少等 1.147 ms，生成之后的共同检查占了大部分时间。不能用冷构建差距估计日常开发收益。
- 这两组测的是小电路的机械操作，不是 IDE 或 sbt 源码增量编译、纯仿真吞吐或 AI 交卷时间。换一批工程要重新测量。

### 复测环境

Linux x86-64，Ryzen 9 7945HX，固定 CPU 10、12 两个物理核心，未隔离后台任务。两组记录的一分钟负载范围依次为 0.35～3.94、1.31～1.41。采用 [Chisel 7.17.0](../experiments/stage94/chisel/README.md)（Scala 2.13.18、firtool 1.162.0）、[SpinalHDL 1.15.1](../experiments/stage94/spinal/README.md)（Scala 2.13.12）、OpenJDK 21.0.12.1、[Veryl 0.23.0](../experiments/stage94/veryl/README.md) 和 Icarus 12.0。

按[测量说明](../experiments/stage94/measure/README.md)准备依赖，给两次测量指定不同的新目录。离线复核本次样本无需外部 HDL 工具：

```sh
python3 -m experiments.stage94.measure.summary docs/measurements/hdl-review/edits.csv
python3 -m experiments.stage94.measure.summary docs/measurements/hdl-review/warm.csv
```

## 生成的硬件有什么差别

本次对 XDL [重放了 12 档、4,462 步](measurements/hdl-review/replay.json)，涵盖六类电路。每档的 Verilog、SystemVerilog、字级和门级 RTLIL 共 48 份输出，与 `728c782b` 基线及 `7348fd8b` 候选各自逐字节相同。可用[原生回放和四格式导出](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/experiments/stage94/xdl/README.md)指定 `XDL94=target/release/xdl` 复查。

下表沿用[第 94 阶段实测及第 103 阶段复核](stage-94.md)，未重新综合或布线。四种语言的六题均通过共同的 SV、通用综合和 iCE40 模型检查。表中为 HX8K 上的 **LUT4 数**，每类取一档；总线题只比较接在同一 RV32I 核上的外设。

| 电路 | XDL | Chisel | SpinalHDL | Veryl |
| --- | ---: | ---: | ---: | ---: |
| 17 位、深度 3 的 FIFO | 78 | 61 | 63 | 62 |
| 9 位两级乘加 | 228 | 228 | 228 | 231 |
| 五路仲裁器 | 23 | 30 | 41 | 33 |
| 双时钟事件桥 | 10 | 6 | 14 | 8 |
| 3×5 阵列 | 614 | 614 | 614 | 615 |
| 三端点总线外设 | 60 | 62 | 60 | 55 |

**写法和代价要一起看。** XDL 队列原实现会清零空尾槽。若该槽不可见且没有擦除要求，[改为保持旧值](measurements/stage-94/holding.json)可从 78 降到 61 个 LUT4，但打包后仍是 80 个逻辑单元。五路仲裁器中，XDL 用 10 位触发器和 23 个 LUT4，SpinalHDL 用 7 位和 41 个。三个种子下[同域寄存器间的建立频率估计](measurements/stage-94/baseline.json)分别是 84.253～91.191 和 120.192～128.403 MHz。面积更小不保证频率更高。

144 次布局布线中 120 次成功，另 24 次因阵列的 288 或 268 个引脚超过封装容量失败。不能据此比较阵列布线频率，也不能把乘加移位寄存器的频率当成输入乘法路径的吞吐。含硬 RAM 的工程优先用 [RTL 或字级 RTLIL](stage-101-devices.md)，通用门级展开可能耗尽触发器。

## 语言和工具各自适合什么

| 参照 | 已有能力与取舍 | 对 XDL 的启发 |
| --- | --- | --- |
| Chisel | Scala 的[类型参数](https://www.chisel-lang.org/docs/explanations/polymorphism-and-parameterization)可让队列保留载荷类型；[结构化连接](https://www.chisel-lang.org/docs/explanations/connectable)处理方向；[SInt](https://www.chisel-lang.org/docs/explanations/data-types)保留符号 | 优先补齐数值类型和连接约束。只为可验证的硬件复用需求引入类型参数，无需引入宿主语言 |
| SpinalHDL | [Stream](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/stream.html) 组合缓冲、仲裁和位宽转换，并提供[时钟域](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/clock_domain.html)与 [AXI4 组件](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Libraries/Bus/amba4/axi4.html) | 借鉴可组合的流控接口，把通用握手与具体协议分开，后者使用可选库 |
| Veryl | 同为独立 HDL，已有[泛型](https://doc.veryl-lang.org/book/05_language_reference/14_generics.html)、[时钟域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)、[内置仿真](https://doc.veryl-lang.org/book/06_development_environment/07_simulator.html)和 [SV 源码映射](https://doc.veryl-lang.org/book/06_development_environment/12_source_map.html) | 最接近 XDL 的对照对象。比较同一修改能否从仿真、不同网表和时序报告追到同一行源码 |
| Amaranth | 用 Python 组合[带方向的接口](https://amaranth-lang.org/docs/amaranth/v0.5.8/stdlib/wiring.html)，也能[输出 RTLIL](https://github.com/amaranth-lang/amaranth/blob/v0.5.8/amaranth/back/rtlil.py) | 借鉴接口检查与验证组织，普通 XDL 工程继续只要求一个程序 |
| SystemVerilog | [IEEE SystemVerilog 与 UVM 标准](https://www.accellera.org/downloads/ieee)为验证环境和现有 IP 提供共同接口 | 保留可读 SV，优先让断言、波形和外部验证结果对应到 XDL 的实例与采样沿 |

**XDL 的工程优势在于这些能力可以一起使用。** 一个独立的 `xdl` 完成检查、解释和四种硬件输出，不强制安装 Scala、Python 或厂商工具。明确的时钟、唯一的 `next` 和具名驱动让工程师能逐项核对状态变化；[会话、重放与源码映射](stage-100.md)让自动修改可以定位首错、修复并复跑。非标准库和厂商原语按[显式路径](stage-99.md)接入。

[编译期计算](compile-time.md)将精确除法、指定取整、类型布局和局部函数与硬件运算分开。[阵列顶层](compile-time-integration.md)把两个分块数改为不可覆盖的派生值，调用方需要指定的参数从 9 个减至 7 个。两档各复用 8 个定义中的 7 个，去除来源注释后四种硬件输出不变。代价也要保留：[点阵工程](compile-time-hold.md)中，非法 MODE 的首错 P95 比原内联写法多 5.330 和 5.861 微秒，因为必须先检查派生项。

## 哪些差距会改变工程选择

1. **数值与布局。** [补码乘积](stage-95-signed.md)为 −1 时，五位 `uint` 的值是 31，直接写 `smul(a,b) > 0` 会得到真。现有程序须显式判符号，原生有符号类型仍在试验。可变形状用[静态生成与打包](stage-96.md)能实现，但下标、切片、位序和跨端口的类型身份仍需额外维护。[类型参数试验](compile-time-types.md)尚不足以取代常规参数化。
2. **接口与验证。** [双源单槽的 11 个故障](stage-98-properties.md)中，静态接线检查检出 3 个，通用引脚检查检出 10 个，独立事务参考检出全部。轮转时机错了仍可能满足握手规则。已有[外部形式反例回放](stage-98-properties-formal.md)，原生时序断言、覆盖与形式工具的统一入口仍有差距。
3. **标准库与长仿真。** 开发版[正式库](../stdlib/README.md)有 5 个逻辑键、13 个公开组件。[总线子集](stage-97-protocols.md)仍需按路径接入试用库。在[两项常驻换激励实验](stage-100-orc.md)中，测到 16,384 拍仍未看到 ORC 在完整回包上摊平编译成本。短反馈快不能推出长仿真快。
4. **AI 修改质量。** [封存的正交编码器题](stage-103-transfer.md)每种语言各一份独立作答。XDL 首稿误用保留字 `step`，更名后与另三份终稿都通过 1,553 拍。XDL 枚举写法用 71 个通用单元，事后改为位运算降到 34 个，和另外三份相同。这个样本提示应补充惯用实现和硬件代价反馈，不能据此给 AI 生产率排名。
