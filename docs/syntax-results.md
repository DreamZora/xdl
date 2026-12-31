# 语法选型记录 · 第一轮

**采用 `next` 作为 Xumi 初始核心语法。** 三套写法都通过了功能与等价检查。决定性差别出现在修改电路时。删掉状态更新后，`next` 能点名缺少定义的寄存器。只调整两个同类型输出的声明顺序，它也能保持原有接线。实现这些约束的代价很小，14 个电路的词法单元总数在本次样例里最低。

这个选择限于[初始文法](syntax.md)中的组合逻辑和单时钟寄存器。`clocked` 和 `step` 只在历史对照中使用。[当前示例](../examples/README.md)由原生 `xumi` 执行；复测本页时，[历史入口](../experiments/example_history.py)从 Git 读取同一修订的三套源码。

## 哪些修改改变了判断

[实验代码](../experiments/syntax/probes.py)在内存中修改源程序，重新展开并使用独立预期验证。事先固定的选择顺序见[实验计划](syntax-plan.md)。

| 变更 | next | clocked | step |
| --- | --- | --- | --- |
| Blink 漏掉计数增量 | 删除整条计数方程，`E_MISSING` 指出 count | 空分支合法地保持，半周期为 3 时第 6 条样本首次失配 | 删除递增字段后 lit 落到计数槽，报 `E_TYPE` |
| 只调换仲裁器两个 bit 输出的声明顺序，外部按名称连接 | 结果不变 | 结果不变 | 静态检查通过，第 2 条样本错误，授权发给另一方 |
| 给两级流水线增加统一使能，冻结两级数据与有效位 | 增加 21 个词法单元，改四条方程 | **增加 9 个**，一个条件包围四次写入 | 增加 17 个，逐字段列出保持状态 |
| 加法器默认参数与显式 W=8，及 W=65 的进位边界 | 通过 | 通过 | 通过 |
| 编码器 req 含 X 或 Z 时，区分未知和已知不等 | 通过 | 通过 | 通过 |

三种使能改动都通过各 64 拍激励，含停顿、气泡与停顿中复位。漏写试验模拟各自自然的删除操作，删除的文本范围不同。把计数公式明确写成错误表达式时，三种方案都可能编译通过。若交换两个具名驱动的右值，同样需要行为检查。这里没有测量模型独立写代码的成功率。

## 十四个电路的检查结果

源文件按方案可分别追溯至 `a36331d88cfe`、`19eb784ffd2b`、`b8b0967084ac`。下表在共同修订 `f85cfef2875d` 运行，链接指向实际源文件。每种方案各 36 组配置、3746 条输入向量，三套共 **11238 条**，均通过。每行的向量数只算一种方案，不重复计算额外边界与故障注入测试。

“单元”是默认实参经同一 Yosys `synth -noabc` 流程的通用单元数，含触发器。三种方案的触发器数逐例相同。数字差异可能来自布尔表达式和优化过程，不能当作工艺面积、频率或功耗结果。

| 电路及重点 | 配置 | 向量 | next 单元 | clocked 单元 | step 单元 | 触发器 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| MUX · 选择位与窄位宽 | 3 | 112 | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/mux/next.xdl) | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/mux/clocked.xdl) | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/mux/step.xdl) | 0 |
| 带进位加法器 · 进位输入与输出 | 3 | 112 | [78](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/adder/next.xdl) | [78](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/adder/clocked.xdl) | [78](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/adder/step.xdl) | 0 |
| 优先编码器 · 最高位优先，零请求无效 | 1 | 16 | [6](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/encoder/next.xdl) | [6](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/encoder/clocked.xdl) | [6](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/encoder/step.xdl) | 0 |
| ALU · 回绕加减、异或、与 | 3 | 224 | [120](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/alu/next.xdl) | [120](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/alu/clocked.xdl) | [120](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/alu/step.xdl) | 0 |
| Blink · 半周期分频与复位 | 8 | 378 | [135](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/blink/next.xdl) | [135](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/blink/clocked.xdl) | [135](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/blink/step.xdl) | 26 |
| 计数器 · 清零优先于使能 | 2 | 192 | [11](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/counter/next.xdl) | [11](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/counter/clocked.xdl) | [11](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/counter/step.xdl) | 4 |
| 移位寄存器 · 新位进入最低位 | 2 | 192 | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/shift/next.xdl) | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/shift/clocked.xdl) | [8](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/shift/step.xdl) | 8 |
| PWM · 零占空比与满刻度 | 2 | 260 | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pwm/next.xdl) | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pwm/clocked.xdl) | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pwm/step.xdl) | 4 |
| 上升沿检测 · 复位首拍 | 1 | 160 | [4](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/edge_detect/next.xdl) | [4](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/edge_detect/clocked.xdl) | [4](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/edge_detect/step.xdl) | 2 |
| 序列检测 · 10101 重叠匹配 | 1 | 192 | [10](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/detect101/next.xdl) | [9](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/detect101/clocked.xdl) | [9](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/detect101/step.xdl) | 3 |
| 轮询仲裁 · 持续竞争和空闲 | 1 | 276 | [10](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/arbiter/next.xdl) | [10](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/arbiter/clocked.xdl) | [12](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/arbiter/step.xdl) | 3 |
| 两级流水线 · 数据与气泡对齐 | 3 | 480 | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pipeline/next.xdl) | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pipeline/clocked.xdl) | [26](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/pipeline/step.xdl) | 18 |
| 单项缓冲 · 阻塞及替换 | 3 | 576 | [20](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/elastic/next.xdl) | [20](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/elastic/clocked.xdl) | [20](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/elastic/step.xdl) | 9 |
| 两项 FIFO · 满时同拍出入 | 3 | 576 | [50](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fifo2/next.xdl) | [50](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fifo2/clocked.xdl) | [50](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/fifo2/step.xdl) | 18 |
| 合计 | 36 | 3746 | 512 | 511 | 513 | 95 |

- 101 检测器用逻辑与或条件选择器表达相同结果。仲裁器的 `step` 为整组状态增加忙闲选择，生成的逻辑略多。其余 12 项的总单元数一致，不能据此推断每个门都相同。
- [等价检查](../experiments/syntax/equivalence.py)将 `next` 分别与另外两种写法对照，36 个具体配置共 72 组 Yosys 检查全部通过。假设同周期、相同状态编码及对应状态点。额外交换仲裁器输出的反例未通过。该检查不覆盖任意参数、重定时和四态等价，也无法独自排除共用前端的错误。
- [分频专项](../experiments/syntax/verify_rtl.py)对半周期 1、2、3、5、8、9 运行多个完整周期，覆盖应当翻转时再次复位。默认 25,000,000 拍和 4,294,967,299 拍另做启动、临界状态预置、翻转与综合检查，未逐拍跑完超长周期。
- [握手参考模型](../experiments/syntax/cases_flow.py)在边沿前采样正在交付的数据，边沿后检查新的队首与就绪信号。注入“出队时没有补入就提前清零”的错误，旧的沿后检查漏掉，新检查在第 11 拍检出预期 74、实际 0。

## 规模与耗时

环境为 Linux x86-64、AMD Ryzen 9 7945HX、Python 3.14.4、Icarus Verilog 12.0、Yosys 0.52。耗时来自同一个 Python 进程、单线程顺序执行，[测量脚本](../experiments/syntax/measure.py)中没有复用已解析的电路。词法单元取自本实验分词器，模型分词、排版行数和硬件代价是不同指标。

每格为有效行 / Xumi 词法单元 / 编译中位数（µs）。默认参数，每份预热 1 次，交错测量 21 轮，种子 42。
计时含解析、展开和 RTL 生成，排除进程启动、文件读写、仿真与综合。合计耗时取每轮全部电路用时之和的中位数。

| 电路 | next | clocked | step |
| --- | ---: | ---: | ---: |
| adder | 9 / 84 / 68.2 | 11 / 85 / 69.3 | 8 / 82 / 67.1 |
| alu | 7 / 74 / 68.2 | 15 / 88 / 77.3 | 9 / 74 / 65.4 |
| arbiter | 17 / 112 / 90.8 | 21 / 108 / 93.7 | 12 / 117 / 96.4 |
| blink | 13 / 107 / 88.3 | 17 / 109 / 92.5 | 11 / 110 / 90.5 |
| counter | 9 / 81 / 61.3 | 15 / 86 / 70.9 | 9 / 86 / 65.7 |
| detect101 | 14 / 96 / 78.9 | 19 / 99 / 87.2 | 13 / 97 / 82.0 |
| edge_detect | 11 / 64 / 52.2 | 11 / 64 / 52.2 | 9 / 67 / 55.3 |
| elastic | 15 / 128 / 98.3 | 21 / 122 / 101.4 | 11 / 127 / 97.1 |
| encoder | 8 / 63 / 55.1 | 16 / 76 / 73.0 | 10 / 61 / 55.2 |
| fifo2 | 24 / 204 / 168.8 | 34 / 202 / 179.2 | 21 / 199 / 165.2 |
| mux | 5 / 49 / 36.7 | 11 / 57 / 46.1 | 5 / 49 / 37.2 |
| pipeline | 17 / 118 / 93.3 | 19 / 115 / 91.3 | 10 / 115 / 87.0 |
| pwm | 12 / 88 / 71.2 | 12 / 88 / 72.5 | 10 / 91 / 73.3 |
| shift | 9 / 87 / 64.4 | 11 / 88 / 68.6 | 9 / 92 / 72.5 |
| 合计 | 170 / 1355 / 1172.1 | 233 / 1387 / 1217.9 | 147 / 1367 / 1175.9 |

`step` 行数最少，`next` 的词法单元比它少 12 个，差距不到 1%。计时很接近，进程内小样例的差异不足以证明某种语法在生产工具链中更快。未测原生仿真吞吐、项目级增量编译、真实 AI 修复用时或工艺映射。后续应按[相近项目的风险记录](related-projects.md)扩大到多级参数转发、深存储器和循环反压。

## 复现

在仓库根目录运行。Python 原型只用标准库。外部仿真与等价检查要求系统能找到 `iverilog`、`vvp`、`yosys`。

```sh
python3 -m unittest discover -s experiments/syntax -t .
python3 -m experiments.syntax.check next clocked step
python3 -m experiments.syntax.verify_rtl next clocked step
python3 -m experiments.syntax.equivalence
python3 -m experiments.syntax.probes
python3 -m experiments.syntax.measure
```

单独复查一个方案可把前三个方案名换成一个。历史修订可用 `git show a36331d88cfe:examples/blink/next.xdl` 等方式查阅。
