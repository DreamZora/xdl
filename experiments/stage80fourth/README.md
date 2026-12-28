# 第四轮独立修改的预登记

遵循[选择和译码的第四轮条件](../stage80select/README.md#后三轮的进入条件)。实验组件固定为 `4d8257c6` 的 [checked](../stage80select/library/checked)，仅用同修订的[对偶实现](../stage80select/library/dual/IndexValid.xdl)替换副本中的私有模块。两组使用 RC2 `4332b874` 的解包程序、库和同版 ORC。四个[起点](start)均为新写的固定端口调用方，与保留工程隔离。此处不接触保留任务或其结果。

## 作答预算

依次发出 Select 显式、Select 库、Decode 库、Decode 显式四个任务。提交顺序由调度决定。每题两个独立会话，四次均不继承组织者上下文，不读另一份实现或测试。使用相同的默认模型设置、[公开题面](TASK.md)和工具限制。回答区与起点按题目和写法分目录。给每位作答者的指令如下，仅替换两个路径字段。

> 你参加一次独立 XDL 修改。题目为 NAME，写法为 STYLE。请勿转交他人。仅可从仓库根运行 git status -sb 确认工作区，然后读取 experiments/stage80fourth/TASK.md 及 experiments/stage80fourth/start/STYLE/NAME.xdl。不得读取其它资料、其他会话或调用编译器。将完整首稿一次性写到 experiments/stage80fourth/first/STYLE/NAME.xdl，不再改动，不提交。完成后简述改动在何处以及保留非法下标行为的方式。

每位一次首稿。组织者冻结首稿后统一隐藏验收。失败时仅反馈首个诊断或首个反例，允许原会话一次修复，另存 repair。超时和失败留在分母。没有另设墙钟、token 硬限，无法取得的量标为未测。重放旧答案和人工验证均不计入独立 AI 数。所有文件在同一工作区，隔离靠独立会话、指令和可见工具记录，未设置文件系统访问控制。

## 隐藏验收

[输入及预期](./__init__.py)已固定，两种写法按同一题共用。起点与答卷均复核。

1. 核对签名、位宽、无时钟与状态、旁路及库的实际源文件和参数。统计改动行、越界修改、库和调用方的责任归属。错误接线或额外状态均失败。
2. 对每个下标位穷举 0、1、X。选择器额外交叉全零、全一、非对称字、逐位单一和逐位替换 X。旁路保留已知值和 X。沿用[首轮](../stage80select/__init__.py)按下标补全求逐位共识。静态解释器和指定 ORC 检查全已知输入，解释器用未复位停钟寄存器和 known 掩码重放全部行。核对首个差异的输入、位置和实际输出。
3. 双 RTL 先各自单独解析。双 RTL、字级和门级 RTLIL 均回放通用综合前后，分别对独立预期核对，额外 X 也失败。按格式报告组合单元、最长门级、触发器与展开规模。记录代价增加，不从通用结果推断器件时序。
4. 对每份修改后的答卷，在临时副本将 valid 固定为真，检查两引擎在第一个非法地址处的错误值、定位及撤回恢复。另验第一份额外 X 或错值不会被回放判为通过。注错不是独立修改。

## 从仓库根复测

离线校验使用 `python3 -m unittest discover -s experiments/stage80fourth -t .`。按[第一轮环境](../stage80select/README.md#从仓库根复核)准备同修订 RC2 静态解包目录与 ORC、Python 3.14、LLVM 21、Icarus 12.0 和 Yosys 0.52。程序核对实包、库根和[对偶试验归档](../stage80select/library/dual/results.json.gz)中的摘要。生成的停钟测试模块、注错副本和各格式硬件文件均在临时目录中。

```sh
set -eu
build=target/p83build/one
set -- --compiler "$build/dist/kit/xdl" --orc "$build/jit/release/xdl"
python3 -m experiments.stage80fourth "$@" --quick > target/fourth-software.json
python3 -m experiments.stage80fourth "$@" > target/fourth.json
cmp experiments/stage80fourth/results.json target/fourth.json
```

`--quick` 只验签名、IR、两引擎、软件注错与复原。全量还验各格式综合前后、无触发器、无组合环、单元数和组合逻辑深度。`first` 是四份原始答卷，`start` 是起点。`changes` 统计起点到对应文件的增加和删除行数。`events` 是完整含 X 输出序列的摘要。`injected` 仅记录有意注错时的首个诊断。无错首稿不另造诊断或修复文件。[报告](../../docs/stage-80fourth.md)区分独立修改和自动重放。
