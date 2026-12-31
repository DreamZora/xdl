# 五个 AI 开发项目怎样证明一次修改有效

[工程管理综述](../ai-engineering.md)比较了项目组织方式。这里沿着一条具体失败追问，假设代理重排仲裁器的两个同型输出后，仿真显示授权给了错误的一方。哪个测试有机会发现它？同时有几个代理在改代码时，怎样确定测到了谁的结果？下文区分公开项目的做法与给 Xumi 的建议。

## Bun 如何隔离并行修改

[Bun 移植复盘](https://bun.com/blog/bun-in-rust)记录了一次并行写入事故。多个代理在同一工作区交叉执行暂存、恢复和重置，彼此干扰。为每个代理复制完整工作区又会耗尽磁盘。团队把任务分到四个工作树，限制每个代理只提交自己负责的文件，集中编译，再按包分配报错。后期修复测试时，团队保存错误和调用栈，让提出修复、寻找反例、应用修改的代理分工。合并前还人工检查了测试是否真的执行。

对 Xumi，三套前端可以分别改写，位宽规则、共享参考向量和最终集成应有明确负责人。每轮集成记录三个实现的提交号与共用测试版本。若两个代理都改了预期波形，合并前应先用原始向量重放，分别解释每个变化。

## OpenClaw 怎样避免空跑和误用旧产物

Bun 的[测试编写指引](https://github.com/oven-sh/bun/blob/bun-v1.5.0/CLAUDE.md#L35-L50)要求把回归放进对应功能已有的测试文件。OpenClaw 还在[本地运行规则](https://github.com/openclaw/openclaw/blob/df4f8015c540df53afb1c38ce16e0127fba1ec83/contributing/reference/test/local.md#L39-L46)里区分了按文件选测和宽泛过滤。单次运行只选具体测试文件时，默认每次调用至少发现一个文件，全部被排除会失败。其[工作进程管理代码](https://github.com/openclaw/openclaw/blob/df4f8015c540df53afb1c38ce16e0127fba1ec83/scripts/lib/vitest-worker-run.mts#L180-L215)还按清单验证构建产物。

Xumi 原先由两个回归入口分别列出向量模块。漏登记一个新电路时，老用例仍能全绿。现在[共用清单](../../experiments/syntax/suite.py)按方案核对样例文件和默认用例，拒绝空清单、重复参数和空向量。[独立测试](../../experiments/syntax/test_evidence.py)另查约定的 36 组参数，并故意漏掉一组电路验证检查会失败。并发测量应分开输出目录，关联源码和参数摘要，防止将另一路的同名 RTL 当成本轮输出。

## Claude’s C Compiler 如何交接失败

[Anthropic 实验](https://www.anthropic.com/research/building-c-compiler)让每个代理在独立容器领取任务，通过 Git 同步任务文件避免重复认领。代理把已经失败的思路写给接手者。每个环境的快速测试子集保持稳定，换环境后抽样可变。[编译器说明](https://github.com/anthropics/claudes-c-compiler#testing)还把程序、预期标准输出、退出状态和架构跳过标记放在一起，并提供关闭指定优化的开关。

Xumi 可把最小源例、参数、实际激励、复位与采样时刻、首个错误输出和重放命令一同归档。若只留一个随机种子，生成算法变化后可能无法还原。若只保留失配那一拍，则可能丢掉决定仲裁优先级的上一笔握手。缩减失败时，从复位重新执行每个候选前缀，检查错误信号、期望值和实际值是否仍相同。比如输入尚未准备好便读取未定义输出，也会触发仿真失败，却与授权给错对象无关。

## Aider 如何比较两次实验

Aider v0.79.2 的[基准实现](https://github.com/Aider-AI/aider/blob/v0.79.2/benchmark/benchmark.py#L840-L904)记录模型、编辑格式、提交、每次尝试结果、耗时、费用和超时。运行测试前会从原目录复制存在的测试文件。另一个细节关系到复测可信度，程序会[读回已有结果](https://github.com/Aider-AI/aider/blob/v0.79.2/benchmark/benchmark.py#L625-L637)，能解析时直接返回。

对照 Xumi 两种诊断时，应为每组实验分配独立结果目录，固定模型、题目和修复预算，独立保存验收向量。区分编译失败、仿真失配、超时和未执行，分开报告首次通过率与一次反馈后的累计通过率。旧结果可用于同条件续跑，换了提示文件则应重新评测。

## Codex 怎样更新指引和快照

Codex 的[历史指南](https://github.com/openai/codex/blob/4875084025582f9443afeb907e2aa20644241dda/AGENTS.md#L157-L174)将生成、列出、审阅、接受快照分开。[测试宏](https://github.com/openai/codex/blob/4875084025582f9443afeb907e2aa20644241dda/codex-rs/tui/src/chatwidget/tests.rs#L180-L210)显式指定快照路径和名称。该版本的根指引[后来被移除](https://github.com/openai/codex/commit/18131270fe82ef947830840eb5d6923d4b82609f)。复盘代理行为时，应引用当时的指引版本。

Xumi 更新测试命令时，宜在同一变更中修改[根指南](../../AGENTS.md)，并从干净工作区试跑。遇到仲裁器问题，可先运行 `python3 -m experiments.syntax.probes`。现有[错位实验](../../experiments/syntax/probes.py)交换两个输出的声明顺序，要求具名连接仍正确，同时确认位置绑定会在第 2 个样本失配。保留这种能主动检出错误的测试，才能解释为什么某次 RTL 快照变化值得接受。
