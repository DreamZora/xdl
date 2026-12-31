# F02 启动控制与状态优先级

[预登记](../../../docs/round1-protocol.md)把状态写意图、接受和结果提交分开。[独立状态模型](reference.py)先在 `f19eaf0` 冻结。[显式 XDL](Launch.xum)和[首份报告](report.json)在 `d2bc2c3`。这里用引脚表示任务与末写响应，属于 [F02 控制寄存器](../../../docs/language-feedback.md#f02-的适用边界)的一项试验。总线、固件、计算、内存内容和响应身份仍待 [N4a 和 N4b](../../../docs/npu-plan.md) 验证。不能把同一控制机制用于新外设计作第二类需求。

## 单任务合同

- 上升沿、同步高有效复位。复位沿前仍能观察旧值，复位沿撤销在途任务、清空两份配置和全部状态。外部应同时丢弃旧响应。此包装不区分多个任务的响应。
- 每个 `start` 高电平采样代表一次独立请求。按沿前空闲接受，沿后 `launched` 拉高一拍，锁存沿前的 8 位配置。配置写始终更新暂存值，包括启动同拍和运行期间。忙时拒绝启动，包括最后一次写响应同拍。外部需自行把一次总线事务转换为一次请求。
- 任务运行时 `issue_last` 表示末写已发出。只有随后处于等待状态时的 `response` 能结束任务。成功置 `done`，错误置 `failed`，忽略提前或多余的响应。状态一直保留到清除或下一次接受启动。同拍新状态优先于清除。没有自动超时，也没有零延迟写响应。

## 单独替换状态更新

[试验](priority.py)只改第 30、31 行的两个单比特状态，保留所有事件定义、位宽、复位与引脚。两种方法均展开到普通 XDL。库辅助 `sticky_bit` 强制调用者给出置位和清零碰撞时的赢家。两个式子和交换成功位优先级的错误版本都与手写逐字节一致。通用候选 `ordered_bit` 让靠前的条件优先，全不满足就保持原值。它拒绝空列表、同名重复条件和非位值。比如成功位展开为以下写法。

```text
next success = succeeded ? 1 : (dismiss ? 0 : success)
```

[候选报告](ordered.json)和手写各 3,736 拍。定向序列后，从空闲、发起、运行、等待、成功和失败六种可观察状态分别穷举七个二值控制输入的 128 种组合，使用一组不同的新旧配置，未穷举数据。两版都接受 740 次启动，其中 146 次成功、145 次失败、449 次被复位取消，另有 98 次忙时拒绝。解释器、ORC、SV、V、字级 RTLIL 和门级 RTLIL 的综合前后合计十条路径逐拍对照。两版以下故障均命中同一沿后首差与输出位置。

| 编译成功的改动 | 源行 | 拍 | 首差 |
| --- | ---: | ---: | --- |
| 启动同拍取新配置 | 29 | 3 | active 从 58 变 181 |
| 忙时再次启动 | 18 | 4 | launched 从 0 变 1 |
| 运行时改写快照 | 29 | 5 | active 从 58 变 193 |
| 末写发出即结束 | 20 | 7 | busy 从 1 变 0 |
| 清除优先于新成功 | 30 | 9 | done 从 1 变 0 |
| 把错误响应当作成功 | 21 | 13 | done 从 0 变 1 |

手写和候选各 41 行，试验工具另有 58 行。首稿用 `accept` 命名，首条诊断为第 18 行第 13 列 `E_NAME`，改为 `begin_task`。两版四种输出分别经 Yosys `synth -flatten -noabc` 后均为 21 个触发器，合计单元从 41 变为 38。复查 SV 综合结果，带使能的触发器从 16 增至 18，组合逻辑少两个与门和一个非门。单元类型有变，不能直接推断物理面积和时序收益。

**第一轮决定**　保留显式写法，字段规则供库或生成器试用。顺序表可检查重复条件名，但不知道不同条件是否重叠，也不能从类型判断工程需要哪一种优先级。转换后诊断仍指向展开文件，尚未定位回规则。无独立迁移、人工或 AI 修改、耗时和器件测量，未证明扩展语言能缩短迭代。

## 从仓库根复测

使用 Python 3.10+、Icarus、Yosys 以及分别启用解释器和 [LLVM ORC](../../../docs/stage-7d3.md) 的 release 构建。调整第二份二进制路径即可。加 `--quick` 会跳过八条硬件路径。两份报告按相同编译器、源码和工具版本对比。

```sh
python3 -m unittest discover -s experiments/round1/control -t .
python3 -m experiments.round1.control --compiler target/release/xumi --orc target/n2/orc/release/xumi > target/round1-control.json
python3 -m experiments.round1.control --ordered --compiler target/release/xumi --orc target/n2/orc/release/xumi > target/round1-ordered.json
cmp experiments/round1/control/report.json target/round1-control.json
cmp experiments/round1/control/ordered.json target/round1-ordered.json
```
