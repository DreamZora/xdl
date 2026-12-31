# HDLAgent 与 HDLEval 如何判断代理真正修好了电路

**给 Xumi 的结论**　分开记录首次编译、首次行为正确和反馈后修复。通过编译的 Blink 仍可能晚一拍翻转。等价检查若没跑完，同样没有足够证据判它正确。下文依据作者论文与公开源码，未复跑外部模型或题集。

## 作者怎么组织反馈和评分

[HDLEval 论文](https://ieeexplore.ieee.org/document/10691770/)让不同 HDL 使用共同的自然语言需求、模块接口与参考 Verilog，生成结果转成 Verilog 后做逻辑等价检查。作者将题目分为组合与时序两组。时序组还包含触发器、移位寄存器和计数器。公开的 [HDEval 题目格式](https://github.com/masc-ucsc/hdeval#create-a-benchmark)用 `pipeline` 标出有无状态，这个标记没有描述延迟、复位极性或允许的启动周期。跨语言排名应同时公开共同支持的题目和各自未覆盖的题目。

[HDLAgent 论文 §3、§5](https://arxiv.org/html/2501.00642v1)把语言摘要、少量范例与当前任务放入主上下文。编译失败时保留最新完整代码、错误消息及可选修复示例，丢弃历次失败稿。作者报告只给报错附近几行虽省 token，却使部分模型更容易出错。其编译反馈最多迭代八轮，另用 top@k 统计多次尝试中至少一次成功。例如表 3 只列组合题，top@5 的结果不能代表时序题的一次生成成功率。

## 从代码检查“通过”的含义

HDLAgent 修订 `bd2321e` 的[外层循环](https://github.com/masc-ucsc/hdlagent/blob/bd2321e03d1d60b0656d7ff0992f35f5906a824d/hdlagent/agent.py#L1204-L1251)允许把等价检查的失败信息送回生成阶段再编译。能看见参考反例的修复任务应单列，避免和只收到编译诊断的任务混算。

- [组合脚本](https://github.com/masc-ucsc/hdlagent/blob/bd2321e03d1d60b0656d7ff0992f35f5906a824d/hdlagent/resources/common/comb_lec#L27-L47)在相同输入下比较输出，用 SAT 寻找差异。[时序脚本](https://github.com/masc-ucsc/hdlagent/blob/bd2321e03d1d60b0656d7ff0992f35f5906a824d/hdlagent/resources/common/temp_lec#L27-L75)先运行 `equiv_induct -seq 32`，未证成时另有时序归纳路径。按 [Yosys 说明](https://yosyshq.readthedocs.io/projects/yosys/en/0.31/cmd/equiv_induct.html)，前者证明观察点连续一致一段时间后不会再分歧。还需独立验证从复位到这段一致状态的过程。后备路径按参考文件是否含 `reset` 设置约束，单写 `rst` 就可能漏设。
- 两个脚本的首次求解分别限时 25 秒和 30 秒，收到超时码 124 都会输出 `SUCCESS`。[调用方](https://github.com/masc-ucsc/hdlagent/blob/bd2321e03d1d60b0656d7ff0992f35f5906a824d/hdlagent/agent.py#L971-L983)按标准输出中的这个词判成功。这条代码路径有误判风险，无法据此推断论文中有多少题触发过它。

## Xumi 可执行的对照实验

按[题集使用说明](https://github.com/masc-ucsc/hdeval#usage-rules)避免复制外部题文和参考解。用本仓库电路另拟任务，只给代理接口、语法卡和必要的待修源码，把其他实现和最终验收向量隔离。

| 任务 | 给代理的首次反馈 | 独立验收 |
| --- | --- | --- |
| 从文字生成 Blink | 仅编译错误 | 半周期 1、3、9，复位后第 k 拍为 `(k // HALF) % 2`，应翻转时复位优先 |
| 修复加法器丢进位 | 首个失配输入和输出 | 1、8、65 位最大数加一，分别核对低位和进位 |
| 修复 FIFO 满时替换丢数 | 首个失配周期和握手信号 | [独立队列](../../experiments/syntax/cases_flow.py)在边沿前核对交付值，边沿后检查新队首 |

固定模型版本、工具、预算与题目，交错运行三种语法。每题保留首稿，再允许一次修复。按同一总题数报告首稿通过率和修复后累计通过率，附总耗时、模型 token 和工具等待时间。超时、未证明、工具失败分别计数。用[交换授权线的负例](../../experiments/syntax/equivalence.py)和强制超时校验评分器。已有[逐电路结果](../syntax-results.md)可作验收基线，代理成功率仍待实测。
