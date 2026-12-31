# 46c 计数与同步控制

[std.control](../experiments/stdlib/std/control.xum) 试用五个普通 Xumi 组件。分频和循环地址都用“第 N 次使能”的行为，调用方选择使能条件。计数上下限、事件保持优先级和脉冲时长由组件定义，报警、丢弃、背压和分组策略留给工程。没有新增语法、编译器内建或跨域机制。

```sh
target/release/xumi experiments/stage46c/SampleMeter.xum \
  --library std.control=experiments/stdlib/std/control.xum --emit sv
```

文件内写 `import std.control` 后，模块名使用 `control.` 前缀。五个源文件相对声明定位，无第三方依赖。每个实例使用同域 `clk` 上升沿、同步高有效 `rst`，复位沿优先清零全部状态。除时钟和下表列明的无符号向量外，所有引脚都是 `bit`。参数为正整数，`bits(0)` 取 1。以下行为按已知输入计算，所有组件均可每拍采样，无握手、隐藏队列或派生时钟。

## 使用合同

| 组件和参数默认值 | 输入、优先级与输出 | 状态与主要代价 |
| --- | --- | --- |
| [XModulo](../experiments/stdlib/std/XModulo.xum) `N=8` | `clear` 优先回到 0，否则 `enable` 为 1 时循环前进。当前地址 `index` 的范围是 0 到 N−1。组合 `wrap` 仅在未清零、使能且处于末项时为 1，同沿消费 | `index` 与寄存器同为 `bits(N - 1)` 位。递增、末项比较和选择。N=1 时每次有效使能即回绕，综合可消掉寄存器 |
| [XBoundedCounter](../experiments/stdlib/std/XBoundedCounter.xum) `LIMIT=15` | `clear` 优先清零。否则 `up` 加一、`down` 减一，同时请求相消，即使在两端也保持。超出 0 到 LIMIT 的请求被丢弃。输出 `value`、等零 `empty`、等上限 `full` | `value` 与寄存器同为 `bits(LIMIT)` 位。加减、比较与选择。需要无损记账的工程须在上游限制请求 |
| [XEdges](../experiments/stdlib/std/XEdges.xum) | `enable` 有效时比较 `level` 与上次有效样本，初始为低。沿后 `rise` 或 `fall` 指示一拍，停采清指示、保持历史。首个高样本产生上升指示 | 历史及两个输出共 3 位。只检测两次样本间的净变化，不能捕获采样间的所有脉冲。异步输入须先解决跨域 |
| [XPulseStretch](../experiments/stdlib/std/XPulseStretch.xum) `LENGTH=3` | `cancel` 优先于 `trigger`。触发沿后 `active` 立即为 1，连续 LENGTH 拍。重触发从当前沿重新计时。持续触发会持续有效 | `bits(LENGTH)` 位剩余拍数，装载、递减与非零比较。重叠事件合并，不累计触发次数 |
| [XStickyBits](../experiments/stdlib/std/XStickyBits.xum) `W=8` | `set_bits`、`clear_bits` 与输出 `pending` 各 W 位。逐位置位胜过同位清除，其余保持。读取不清除 | W 位寄存器和逐位逻辑。重复事件合并。只需一次普通寄存器赋值时直接写 `next` 即可 |

**沿前的使能与沿后的指示要分开使用。** 比如 N=3 且持续使能时，第三个上升沿前 `index=2, wrap=1`，沿后变为 `index=0, wrap=0`。`wrap` 是当前请求的组合条件，复位信号只作用于状态更新。复位有效时也可能观测到 `wrap=1`，下游应采用相同同步复位并忽略该沿的交付。设计初稿尝试将 `rst` 混进组合表达式，编译器按禁止把复位当数据的现有规则报 `E_RESET`。若需要独立屏蔽，使用 `clear` 或 `enable`。

## 两组调用与基线

* [SampleMeter](../experiments/stage46c/SampleMeter.xum) 按 `run` 计时，每 N 次采样一次同步输入。`tick` 同沿使能检测，`rise` 和 `fall` 在沿后可见。下一拍锁存高低变化标志，以上升事件点灯并增加待处理数，`drain` 同拍可抵消。默认轨迹第 4 拍停在末项，第 5 拍确认上升，第 6 拍确认新标志胜过清除，点灯被取消，增减相消。`restart` 对齐周期并清计数，保留采样历史。
* [BurstMonitor](../experiments/stage46c/BurstMonitor.xum) 按 `offer & ready` 的成功传输推进地址，末字同沿产生 `commit`、计入未结组并点灯。`abort` 丢弃当前部分组，保留已完成组数。堵塞起止沿由每拍采样给出，开始堵塞的标志延后一拍锁存。默认轨迹第 5 拍停在末地址，第 6 拍同沿计入第一组，第 8 拍出现堵塞。该监测器不阻挡输入，饱和后无法用于精确流量控制。

两个例子分别保留[显式采样](../experiments/stage46c/ref/SampleMeter.xum)和[显式传输监测](../experiments/stage46c/ref/BurstMonitor.xum)。[独立参考](../experiments/stage46c/cases.py)按累计传输次数取模、历史样本作差、截止时间和饱和整数推导输出。首个同步复位后逐拍核对沿后，第二拍起也核对沿前。两组都覆盖停顿、同时事件、运行中复位和恢复。

## 结果与边界

[验收约定](../experiments/stage46c/README.md)写于 `595293a`，组件 `1304bd8`，工程及显式基线 `679fb62`，参考 `9797e91`，检查器 `4a051ea`，[结果与源码摘要](../experiments/stage46c/results.json)见 `292dcd5` 和 `677e494`。14 个独立规格共 5,796 拍。两组工程各取三档，显式版和库版各 2,546 拍。合计 26 个正常运行、10,888 拍，其中配对工程重放相同输入，每对只计一次共 8,342 拍。默认解释器和另建的 ORC 分别完整通过。每个正常运行另验 SV、Verilog、字级 RTLIL 和位级 RTLIL 的原始与综合后输出，共 208 次硬件回放。RTLIL 直接读入 Yosys，原始回放用 `write_verilog` 转写。Icarus 12.0 仿真，Yosys 0.52 执行 `synth -flatten -noabc`，检查层次、端口、原始状态位、组合环及锁存器。

表中依次为 **触发器 / 组合单元 / 最长组合级数**。同格式、同参数下，库版与显式版的 24 组对照三项均一致。零额外代价只适用于这些结构和这次展平流程。组合级数按单比特网表计算，无布线与器件延迟，不能据此推断频率或面积。

| 调用方 | N / LIMIT / LENGTH | SV、Verilog、字级 RTLIL | 位级 RTLIL |
| --- | --- | --- | --- |
| SampleMeter | 1 / 1 / 1 | 7 / 24 / 4 | 7 / 24 / 4 |
| SampleMeter | 3 / 4 / 7 | 13 / 61 / 8 | 13 / 61 / 6 |
| SampleMeter | 17 / 8 / 16 | 19 / 93 / 11 | 19 / 87 / 8 |
| BurstMonitor | 1 / 1 / 1 | 7 / 25 / 6 | 7 / 25 / 6 |
| BurstMonitor | 4 / 3 / 5 | 12 / 58 / 9 | 12 / 56 / 8 |
| BurstMonitor | 17 / 8 / 16 | 19 / 95 / 14 | 19 / 89 / 10 |

独立规格中，模计数取 N=1、3、8、17，饱和计数取上限 1、5、16，逐状态遍历请求组合。沿检测遍历三拍全部使能和电平组合。脉冲长度 1、3、8 逐一覆盖到期前后与取消。事件保持 W=1、3 遍历旧值、置位、清除，W=8 用固定种子抽样。不同格式会改变局部实现，例如上限 16 的独立计数器位级有 39 个组合单元，字级有 38 个。

五个可编译故障在双引擎和四格式综合前后均命中首差。去掉清零对回绕的屏蔽在第 36 拍沿前失败，过早饱和在第 52 拍沿后，停采仍报上升在第 8 拍沿后，触发盖过取消在第 21 拍沿后，清除盖过置位在第 30 拍沿后。另验四种零参数拒绝、两组缺失绑定、隐藏导出和过期映射。两次常驻会话中，等价调换 `XEdges` 条件顺序仅重建它与调用方，另四个子定义复用。未定义信号报 `E_NAME`，主位置指向库文件，次位置指向工程实例。恢复后复用六个定义及执行计划。每次成功的热构建都与冷构建的四格式和映射逐项相同，轨迹另对独立预期。

当前为[标准库试用](stdlib-plan.md#从样例到标准库)。两个用途都是针对合同编写的小型调用方，保留工程、独立 AI 修改和版本迁移仍须在稳定 API 前补测。

## 从仓库根复测

需要 Python 3.10+。完整回放另需 Icarus 和 Yosys。默认编译器用于解释、导出和会话，ORC 单独构建。归档使用 [40 阶段](stage-40.md)的组合构建，只取其 ORC 仿真，两个存储转发试验开关不参与这里的无存储器设计和硬件导出。

```sh
python3 -m unittest discover -s experiments/stage46c -t .
cargo build --release --locked
python3 -m experiments.stage46c --quick
LLVM_CONFIG=llvm-config-21 cargo build --release --locked --target-dir target/control-orc \
  --features llvm-orc,experimental-ram-forwarding,experimental-rtlil-forwarding
python3 -m experiments.stage46c --orc target/control-orc/release/xumi --json target/control.json
```

去掉 `--orc` 时单列未运行。短测省略硬件回放。不同构建的可执行文件摘要和不同工具版本的综合统计可能改变，应按同次运行配对比较。
