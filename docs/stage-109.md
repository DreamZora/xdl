# 第 109 阶段　用同一条响应期限检查仿真与硬件

**“接受后两拍内必须响应”可以直接在引脚上检查。** 新增可选工具 [`xumi_tools properties`](../xumi_tools/properties/)。给出触发、响应和期限即可重放现有输入，或让 Yosys 在生成的硬件上找反例。工具用原工程的解释器复核反例，在首次违例处给出采样拍号、实例路径和源码位置。交付的电路中不插入检查逻辑。

## 调一次保护电路

[两级保护电路](../experiments/stage109/guard.xum)只在 `run` 为 1 时推进。只要连续使能，采到 `trip` 后的第 1 或第 2 个上升沿**之前**应看到 `closed=1`。从仓库根运行，先构建开发版 `xumi`：

```sh
check_guard() {
    python3 -m xumi_tools properties experiments/stage109/guard.xum \
        --trigger trip --response closed --within 2 "$@"
}
check_guard --enable run --sim experiments/stage109/guard.jsonl
check_guard --enable run --formal sv --depth 8
```

- [九拍输入](../experiments/stage109/guard.jsonl)有四次触发。两次按期完成，一次因停顿失去进展前提，一次被复位取消。轨迹在第 1、2、3 拍截断时，分别得到未触发、仍在等待、尚无可判定结果。输入为仅含 `inputs` 的 JSONL，首拍必须复位。
- 仿真需要 Python 3.10+ 和编译器，无需 Yosys。第二条检查另需 Yosys 0.52，结果为 `proved`。可将 `sv` 换成 `v`、`rtlil`、`gates`。用 `--lib`、`--library-root` 和 `-P` 显式提供项目文件、源码库和参数。
- 去掉 `--enable run` 后，停顿不再豁免期限。执行 `check_guard --formal sv --depth 8` 会以状态码 1 退出。本次反例在第 2 拍触发、第 3 拍暂停、第 4 拍沿前读到 0。报告中的 `inputs` 是完整触发前缀，`replay.first` 是解释器首差，`replay.trace.rows` 从[输出驱动](../experiments/stage109/guard.xum#L8)追到寄存器及其来源。这些是静态候选路径；此例需要修正检查前提，而非修改电路。

## 触发、取消和证明的含义

- 只检查单时钟上升沿、同步高复位、已知二态的公开单比特数据引脚。复位名默认为 `rst`，可用 `--reset` 改名。存储、锁存、多域、异步复位和未知位不在本工具的证明范围。复位后的第一个非复位沿就可触发。
- 多个 `--trigger` 取逻辑与。每个满足条件的沿前采样都产生新义务。第 1 到第 N 个后续采样中，任一次响应为高即可满足所有较早的未决义务，不能满足同拍新义务。允许响应已保持为高。这个检查不证明每项事务恰好交付一次、载荷正确或公平服务。
- 同步复位优先并屏蔽当拍业务。`--enable` 为低时屏蔽新触发并取消旧义务，单列为 `premise_lost`；不会冻结倒计时，也不假设使能最终会恢复。需要等到就绪才计时的写法见[连续排空监测](stage-98-properties.md)。
- [仿真](../xumi_tools/properties/__init__.py)按拍号记录未决触发；[形式检查](../xumi_tools/properties/formal.py)在求解副本中独立移位记录最近 N 个触发。有限展开首沿复位，之后输入自由。分别搜索可触发、能观察到回应或期限、实际超时三种见证。每份违例都用真实解释器回放，首差必须与该见证中的首次超时一致；求解器不保证返回全局最短序列。
- 另从**任意二态初始状态**走 N 次转移，再查第 N+1 帧沿前是否超时。此时最初的监测位已全部移出，能到期的只剩窗口起点的触发。若在任意这样的窗口中都找不到反例，且复位后的有限展开确实覆盖了检查点，即可证明任意长度的这条有限期限性质。任意状态窗口的失败可能来自不可达状态，只能削弱证明，不能冒充复位后可重放的反例。

| 状态 | 退出码 | 可以得出的结论 |
| --- | ---: | --- |
| `sampled` | 0 | 轨迹有满足项且无未决违例；另查取消数与前提失效数 |
| `bounded` | 0 | 指定深度内未找到违例，任意状态窗口未获证明 |
| `proved` | 0 | 在上述二态与采样条件下，任意长度成立 |
| `counterexample` | 1 | 已在指定轨迹或求解器见证中复现首差 |
| `error` | 2 | 输入、设计范围或工具执行出错 |
| `not_triggered`、`unobserved`、`pending` | 3 | 未触发、未实际判定或轨迹截断尚未到期 |
| `timeout`、`unknown` | 4、5 | 运行或求解超时、无法确定求解结论 |

## 对照与复测

[预登记](../experiments/iteration/README.md)为 `77f902d1`，[独立广播参考](../experiments/stage109/broadcast.py)为 `34ab79f4`，工具语义冻结于 `c4bb5e83`。公开实验用基线 `b9e43c1a` 的默认 release 和 Yosys 0.52，在 `b2a5c61f` 的编译器上复测，[逐项结果](../experiments/stage109/results.json)相同。未测器件时序。

| 工程 | 合法行为 | 能暴露问题的反例 |
| --- | --- | --- |
| [保护电路](../experiments/stage109/guard.xum) | 双 RTL、字级和门级 RTLIL 都能证明连续使能下的两拍期限。只展开两帧时，触发已可达，尚未能判定 | 注入计数达到 5 后屏蔽输出，深度 4 仅有界通过，深度 8 在第 7 或 8 拍沿前发现错误。另去掉进展前提，四路都在第 4 拍出现反例 |
| [两路广播](../experiments/stage108/split.xum) | 1、8、17 位三档各 269 拍，逐拍核对独立队列模型。每档每端 84 次接受后，83 次下一拍见有效，另一次被复位取消。8 位两端四路均证明 `valid_in && ready_in` 后一拍有效 | 子模块误将接收与 A 端就绪相与，第 3 拍定位到 `split.valid_a` 和 `split.fanout.pending`。若触发只用请求而忽略就绪，第 4 拍会把未接受的请求误作丢失 |
| [独立预约器与归档修改](../experiments/stage109/hold/README.md) | 原预约器四路均证明三拍期限；禁止预约时判为未触发。两份独立修改首稿各通过 16 组共 115 拍隐藏输入 | 漏发、迟发各四路在深度 4 仅有界通过；深度 8 的八份反例逐份复现，恢复后均按时出票。两份作答不用于推断总体修改效率 |

公开两题共 16 份反例，其中 8 份来自错误设计，另 8 份来自错误的检查前提。恢复后原输入都不再违约，部分前缀仍待响应或缺少前提，未计作已响应。公开与独立工程分别检查监测前后的四种硬件文本，逐字节相同。工具只判断已写明的局部期限。[第 98 阶段的错误轮转](stage-98-properties-formal.md)仍需独立的次序参考。

复测中以 17 个 4 位端口必有重复值的组合电路运行 Yosys `sat -timeout 1 -prove duplicate 1`，实际超时文本为 `Interrupted SAT solver: TIMEOUT!`。旧入口将其判成 `unknown`，`7663d296` 修正共享解析并保留[回归](../experiments/stage109/test_properties.py)。求解限时与设计违反响应期限是两类不同的结果。

```sh
python3 -m unittest experiments.stage109.test_properties experiments.stage109.test_cli \
  experiments.stage25.test_formal experiments.stage25.test_trials
python3 -m experiments.stage109 --compiler target/release/xumi
python3 -m experiments.stage109.hold --compiler target/release/xumi
```
