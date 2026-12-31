# 第 25 阶段　从形式反例回到 Xumi

本轮在工具层实现了[形式检查](../xumi_tools/verify/formal.py)与[固定种子试验](../xumi_tools/verify/trials.py)。
Xumi 的语法、仿真时刻与综合结果不需要为断言改变。
[预登记](../experiments/stage25/protocol.md)固定了三个工程、变异、覆盖箱和观察时刻。
[运行记录](../experiments/stage25/results.json)保存了输入文件摘要、工具版本与二进制摘要、每条见证、首差和各个种子的统计。

## 本轮结论

| 原工程 | 独立规范 | 原版等价与断言 | 单处故障 | 故障等价反例与断言反例的最早观测 |
| --- | --- | --- | --- | --- |
| [Adder](../examples/adder/next.xum)，W=8 | [9 位总和与输入进位](../experiments/stage25/Adder.v) | 二态组合全输入证明 | 忽略 cin | 第 1 步 |
| [Elastic](../examples/elastic/next.xum)，W=8 | [单槽缓冲和阻塞时保持](../experiments/stage25/Elastic.v) | 第 2～8 步沿前有界通过 | 阻塞时也写入有效载荷 | 第 4 步沿前 |
| [AlarmPanel](../examples/imports/AlarmPanel.xum)，W=4 | [独立粘滞位与确认后更新](../experiments/stage25/AlarmPanel.v) | 第 2～8 步沿前有界通过 | 电源组误用热告警确认 | 第 4 步沿前 |

- 每行都用了本次 Rust 编译器输出的 SystemVerilog、Verilog-2001、字级 RTLIL 和通用门网表。
  每个格式分别解析和验证。用 Yosys 0.52 展平电路、比较每个输出位。验收另核对展平前的端口方向和宽度。
  Adder 的证明覆盖 17 个二态输入位，共 131,072 种组合。时序结论不延伸到第 8 个沿后或任意长度。
- AlarmPanel 增加第二入口，在临时副本中把首行换成 `import platform.alerts as Alerts`，
  显式绑定 `--library platform.alerts=examples/imports/alerts.xum`。两种入口均保留导出的 Channel、
  私有 Flags 及传递导入的 Trial。核对实际绑定、全部依赖文件摘要、每条形式见证和每组随机结果。
  顶层导入写法不同，其余源码相同，结果一致。撤销绑定报 `E_IMPORT`。
- 四个工程入口各跑原版和变异版。共 32 组硬件检查，16 组原版通过，16 组变异版各自给出
  等价反例和断言反例。32 条反例及 32 条前提可达见证全部用 Xumi 解释器逐拍重放。
  另用 `fe1fd44` 基线二进制复查三个原入口的 24 组检查，见证、随机计分和首差与候选一致。
  基线不支持逻辑键，这一入口未计入旧版。
- 恒假前提使原版 Adder 的等价检查通过、断言报告 `uncovered`。缩短 Elastic 到第 2 步，
  其前提报告 `not_reached`。规格宽度不符、含未知位、工具退出和故意改坏的见证均被拒绝。
  超时和无法辨认的求解结果用解析器测试覆盖，本轮真实 SAT 任务均有确定结论。

## 观察时刻与反例

`Reference` 和 `Monitor` 是独立手写的 Verilog 规范。验证器同时接入被测件和参考件，
比较所有输出，并把被测件的实际输出送入监视器。三项 SAT 查询各自求解，
分别寻找输出不等、`xumi_trigger && !xumi_ok` 违反断言、`xumi_trigger` 为真。
最后一项使用 `-prove xumi_hit 0` 的反例确认前提可达，避免永远不触发时给出通过结论。

组合电路无输入约束。同步电路允许任意初态，仅令第 1 步复位为高，从第 2 步开始检查。
第 n 步读取第 n 次上升沿之前的状态，以及当步输入，没有预设初态全零。
之后的同步复位可以在任一步再次出现。依次使用 `-seq 2` 至 `-seq 8`、
`-set-at 1 rst 1 -prove-skip 1`。在每个深度分别确认三项结果，保存首次出现的完整输入前缀。
SAT 表里的时钟由解释器隐式产生，检查器拒绝把它当数据用。
[独立 Python 模型](../experiments/stage25/models.py)分别使用整数、队列和置位集合，
检查模拟器的每个有效相位，同时单列和 SAT 同相位的首次分歧。

以 SV 的 Elastic 变异为例，`projects.Elastic.mutant.formal.sv.checks.equivalence`
中的见证如下。第 3 步下游未接收，0 应保存在原槽。故障版却在第 3 步写入 247。
第 4 步虽再次复位，沿前的输出仍须保留旧值。

| 步 | rst | valid_in | data_in | ready_out | 独立预期与实际 data_out |
| --- | ---: | ---: | ---: | ---: | --- |
| 1 | 1 | 0 | 0 | 0 | 首沿前无样本，沿后均为 0 |
| 2 | 0 | 1 | 0 | 1 | 沿后均为 0，槽已满 |
| 3 | 0 | 1 | 247 | 0 | 沿后预期 0，实际 247 |
| 4 | 1 | 0 | 0 | 1 | 沿前预期 0，实际 247，沿后均为 0 |

若仅在第 4 步沿后重放，就会错过这条反例。报告把 `difference` 与 `equivalence`
分开保存，前者包括沿后首差，后者只取 SAT 观察点。

## 随机激励与功能覆盖

种子 2501、2502、2503 各启动独立的 `random.Random`。按输入名字典序从实际位宽产生比特，
同步例首拍复位，后续每拍以 1/16 概率请求复位。每组使用同一序列分别测试原版和变异版。
解释器合计 24 组、33,792 个样本，含变异及重复的导入对照。
每个变异的每个种子均复现首差和断言失败。普通试验成功只标记 `sampled`。

| 原版，三个种子合计 | 每种子样本 | 各箱命中次数 | 断言触发 |
| --- | ---: | --- | ---: |
| Adder | 4,096 | cin=0 有 6,160，cin=1 有 6,128，输出进位 6,152，仅因 cin 进位 13 | 6,128 |
| Elastic | 512 | 空转满 280，阻塞 385，替换 212，排空 242，满时复位 36 | 384 |
| AlarmPanel，每入口 | 512 | 同位新报与确认 1,000，清除已置位 668，两组确认不同 1,349，两组同拍上报 1,263 | 1,033 |

Adder 最初三组各 512 个样本，全部漏掉仅因 cin 进位。保留 `initial_512`，
[追加计划](../experiments/stage25/protocol.md#初测后追加的覆盖实验)登记后按同样的种子延长，
逐项复核前缀。三组各在第 2,311、803、831 个样本首次命中，共命中 3、5、5 次。
扩充后的总样本数只计一次前缀。Elastic 少一次断言触发，因种子 2503 的末拍阻塞，
后续没有可观察的下一步。覆盖箱是预登记的功能事件，不代表代码或所有状态覆盖。

## 在其他工程复用

在可信本地工程中提供单个自包含规范文件。`Reference` 的端口名、方向和宽度须与
被测顶层一致。`Monitor` 将这些端口全部作为输入，另输出两个一位信号
`xumi_trigger` 和 `xumi_ok`。每次验证一个条件断言。接口使用普通 ASCII 标识符，
保留 `xumi_` 前缀和模块名 `Reference`、`Monitor`、`XumiCheck`。只支持二态组合电路，
或单上升沿时钟、同步高复位的寄存器电路。不验证多时钟、锁存器、异步复位、存储器、
四态传播或物理时序。规范和输入须由调用者信任并在运行中保持稳定。
尚未进行归纳证明，对规范自身的完整性也没有自动保证。

```sh
cargo build --release --locked
python3 -m xumi_tools.verify examples/elastic/next.xum --compiler target/release/xumi \
  --spec experiments/stage25/Elastic.v --target gates --depth 8
```

CLI 支持 `--target sv|v|rtlil|gates`、`-P`、`--lib` 和可重复的 `--library KEY=PATH`。
标准输出为 JSON。状态和退出码如下。

| 退出码 | 状态 | 含义 |
| ---: | --- | --- |
| 0 | `proved` 或 `bounded` | 组合证明或给定深度内通过，另有前提见证 |
| 1 | `counterexample` | 至少一项反例，见 `checks` 的步号和输入 |
| 2 | `error` | 接口、工具、输入或见证格式错误 |
| 3 | `uncovered` | 组合前提不可达，或时序前提在界内未达 |
| 4 | `timeout` | 求解或外部进程超时 |
| 5 | `unknown` | 单项查询的结论缺失、重复或无法识别 |

复用随机检查时，调用方提供独立的逐拍参考、断言触发与检查、各覆盖箱谓词。
以下片段用现有规范演示 Python API。

```python
from experiments.stage25.models import CASES
from xumi_tools.verify.formal import interface
from xumi_tools.verify.trials import score, simulate, stimulus

case = CASES["Elastic"]
command = ["target/release/xumi", case.source]
top = interface(command)
frames = simulate(command, top, stimulus(top, seed=2501, count=512))
print(score(top, frames, case.reference, case.monitor, case.events))
```

## 完整复测与离线重放

需要 Python 3.11+、Rust release 程序和 Yosys 0.52。本次实测 Python 3.14.4。
从仓库根运行，保持原有源码和依赖文件不变。单测缺 Yosys 或编译器时会跳过硬件项，
完整报告要求实际执行。`--baseline` 可选，使用 `fe1fd44` 的默认 release 二进制。

```sh
exe=target/release/xumi
XUMI_COMPILER="$exe" python3 -m unittest discover -s experiments/stage25 -t .
python3 -m experiments.stage25 --compiler "$exe" --json target/25.json
python3 -m experiments.stage25 --compiler "$exe" --replay experiments/stage25/results.json
```

`--replay` 只用当前 Xumi 解释器复查保存的见证与固定种子，比较输入摘要、首差、覆盖和前缀。
它不会再次调用 Yosys，无法独立复核“无反例”的结论。要重做证明，执行不带 `--replay`
的完整命令。增加 `--baseline "$old"` 后还会在旧程序上重跑原有三个入口，
以同一求解器核对完整结果。不同求解器或版本可能选出不同的合法见证。
