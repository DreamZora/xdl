# 用 AI 迭代工具链的工程实践

Xumi 的一个典型任务是让代理修改参数化模块、看到第一处错误、修正后用独立预期验证输出。衡量效率的单位是完成这样一次正确修改所花的时间。下面将项目公开做法和对 Xumi 的建议分开。项目作者的使用量是自述，无法证明某条规则带来了多少提速。

## 五个项目如何组织工作

| 项目与证据 | 具体做法与适用边界 | 在 Xumi 中怎样用 |
| --- | --- | --- |
| **Bun** · [团队移植复盘](https://bun.com/blog/bun-in-rust)、[v1.5.0 CLAUDE.md](https://github.com/oven-sh/bun/blob/bun-v1.5.0/CLAUDE.md#testing) | 作者报告用约 50 个 Claude Code 工作流在 11 天里做 Zig 到 Rust 的移植。先试 3 个文件，让独立审查者找差异，再扩大规模。沿用已有的 TypeScript 测试，指南特别说明如何运行工作区刚构建的版本。 | 换后端前冻结输入和期望轨迹，先跑一个小电路。记录可执行文件的来源和实际跑过的用例数。新语言需要先积累这些预期，无法直接套用移植工期。 |
| **OpenClaw** · [作者访谈，00:24:14](https://lexfridman.com/peter-steinberger-transcript/)、[固定版本 AGENTS.md](https://github.com/openclaw/openclaw/blob/df4f8015c540df53afb1c38ce16e0127fba1ec83/AGENTS.md#L4-L38) | 作者说项目大部分由 Codex 构建。根指引要求从实际入口复现，找到最早出错的操作，按路径查局部规则，并隔离并行写入。 | 从源例追到首个偏差。若展开时已丢掉进位，在展开或类型规则处修复。避免在每个后端分别补位。 |
| **Claude’s C Compiler** · [Anthropic 实验](https://www.anthropic.com/research/building-c-compiler)、[项目自述](https://github.com/anthropics/claudes-c-compiler) | 16 个代理能各领一个失败测试。面对同一次内核构建失败时，团队用 GCC 混合编译来缩小失败集合。快速测试对同一代理保持抽样稳定，长日志单独保存。作者指出生成程序的性能仍有差距。 | 按可复现的失败分工，固定样例与种子。先缩小到一个模块、一组参数、首个失配周期。用独立模型检查共享前端，另测工具耗时与电路质量。 |
| **Aider** · [v0.79.2 发布记录](https://aider.chat/HISTORY.html#aider-v0792)、[测试接口](https://aider.chat/docs/usage/lint-test.html)、[基准说明](https://github.com/Aider-AI/aider/blob/v0.79.2/benchmark/README.md#L86-L116) | 该版本自报 93% 的代码由 Aider 写出。工具用退出码判断是否要修复，基准分开统计首次和再次尝试后的累计通过率。 | 给代理稳定错误码和可操作的诊断。用相同输入对比两种语法或两版诊断，统计一次修复到底能解决多少问题。 |
| **OpenAI Codex** · [团队的 AI 审查实践](https://openai.com/index/introducing-upgrades-to-codex/)、[历史版 AGENTS.md](https://github.com/openai/codex/blob/4875084025582f9443afeb907e2aa20644241dda/AGENTS.md#L61-L64)、[移除记录](https://github.com/openai/codex/commit/18131270fe82ef947830840eb5d6923d4b82609f) | 团队使用 Codex 做代码审查。被引用的历史指引先跑改动包，涉及共享核心或协议时再跑整套测试。该文件后来被移除。 | 将验证范围与影响面绑定。修改一条诊断先查负例，修改公共位宽规则则覆盖展开、优化、RTL、网表与仿真中所有已支持的路径。 |

## 根指引写什么

OpenAI 的[另一项内部产品实验](https://openai.com/index/harness-engineering/)把过长的根指引拆成简短入口和可按需阅读的文档，并用工具检查重复出错的规则。这与 Codex 公开仓库的历史是两件事。

两项实证研究也给出不同信号。[对 10 个仓库、124 个 PR 的实验](https://arxiv.org/abs/2601.20404)观察到耗时中位数和输出 token 下降。[另一项跨代理研究](https://arxiv.org/abs/2602.11988)发现上下文文件会扩大探索范围，可能提高推理成本、降低成功率。两者任务与指标不同。给 Xumi 增加常驻说明时，优先保留能改变下一次操作的内容。

| 放置位置 | 适合的内容 | 更新时机 |
| --- | --- | --- |
| [根 AGENTS.md](../AGENTS.md) | 目标、硬约束、任务入口、可用命令、验证顺序、如何报告未验证项 | 当前入口或长期约束发生变化 |
| 研究与设计文档 | 原始证据、替代方案、可证伪的假设、放弃方案的理由 | 增加证据或作出决定时，标明状态和适用版本 |
| 测试与自动检查 | 可复现的反例、正确输出、禁止出现的回归 | 发现重复错误时优先增加能失败的检查 |
| 未来的子目录指引 | 只在该目录有意义的命令、依赖和容易误用的操作 | 局部工作流确实分化后再添加 |

[Codex 加载说明](https://developers.openai.com/codex/guides/agents-md/)描述了从仓库根到工作目录的查找顺序。按 [Claude Code 文档](https://code.claude.com/docs/en/memory#agents-md)，支持直接读取 AGENTS.md 的版本还要考虑上层 CLAUDE.md 的优先级。Bun 通过[符号链接](https://github.com/oven-sh/bun/blob/bun-v1.5.0/AGENTS.md)维护一份正文。Xumi 的仓库协作规则只维护在根 AGENTS.md。以后需要兼容其他加载方式时，先检查实际加载的文件，再考虑薄入口或链接，避免两份规则漂移。

## 写电路时用哪份资料

[`$xumi`](../.agents/skills/xumi/SKILL.md) 面向使用编译器的电路作者。[三组独立对照](xumi-skill-edits.md)中，精简入口相对原技能减少了查询和补读。新建先定端口与时序，扩展先查共享范围，修复直接从首差开始，重构另核对硬件预算。已有资料够用时不必再读参考或激励；只在需要具体写法时才查询当前构建。

在仓库里可直接指定 `$xumi`。跨工程使用时，可把整个 [xumi 技能目录](../.agents/skills/xumi/)链接到本机 Codex 的技能目录；链接指向同一份维护中的内容。以下命令从受信任的 Xumi 仓库根执行，目标名已有文件或链接时先检查现有来源，不要覆盖。

```sh
skills="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$skills"
if [ ! -e "$skills/xumi" ] && [ ! -L "$skills/xumi" ]; then
    ln -s "$PWD/.agents/skills/xumi" "$skills/xumi"
fi
```

技能不内嵌编译器。目标程序不在 PATH 时，在请求里指明其路径；使用标准库时给出配套的库根。可先从[双实例计数器](../.agents/skills/xumi/references/debug.md)练习：短测试通过，更强的输入在第 4 拍发现停采清空失效，修复后两个实例均应通过完整检查。

## 用一次修改检验流程

[第 156 阶段后的复查](ai-edit-efficiency.md)分开测了首稿、定位、工具等待和漏检。出题时用当前程序先跑示例；比较流程时给两边相同的检查条件，保留原稿、补读记录和独立验收结果。完整计划全部通过仍可能漏掉[停采时的一拍清空](measurements/ai-edits/guard/README.md)。

以“修复宽加法丢进位”为例，先写明两个 8 位无符号输入 255 和 1 应产生 9 位的 256。保留有意回绕得 0 的对照例。再分别检查展开后位宽、优化前后的值以及外部可见输出。若多个后端都得到 0，独立预期仍能发现错误。评审者要能用同一输入重现修复前的差异，并确认对照例没有变。

长期任务交接只需让下一位接手者知道目标、已确认的事实、最小复现、尚未验证的路径和下一项能区分方案的实验。多个代理可分别写测试、实现和审查，但公用语义与预期值的变更应单独说明依据，避免实现和预期一起改错。

[首轮代理试验](agent-trials.md)已保留题目、首稿与独立验收结果。评估 AI 迭代速度时，固定一组自然语言任务，至少包含生成电路、修复诊断和修复行为三类。固定模型版本、预算、可见资料和工具版本，保留独立验收向量。记录首次通过率、一次反馈后累计通过率、超时或失败数，以及从任务开始到通过验收的墙钟时间。按任务配对比较，报告重复次数和波动。另列[工具链分阶段耗时](compiler-evaluation.md)，从而判断该优化语法、诊断、编译还是仿真。
