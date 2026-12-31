# 第 165 阶段：在三个工程中修改、验收和撤回

[首稿、时间和综合结果](../../docs/stage-165-hold.md)使用候选 `e5c589e8`。完成[预登记](../through165/README.md)后，出题者分别封存双钟控制、反压互连和并行计算三套工程。每套有独立的功能修改、故障修复、等价重构，三题都从原工程开始，不能累积前一题的修改。

当前复验以 `.xum` 组织题包。封存的 XDL 答卷从改名前的 `7eaade15` 读取，仅在临时副本中将扩展名改为 `.xum`。复现当时的计时和派题流程请检出原修订，并使用记录所列程序。当前 Xumi 复验不改写原计时。

## 用一个 xumi 复现公开检查

| 工程与原生复查入口 | 功能修改 | 故障修复 | 等价重构 |
| --- | --- | --- | --- |
| [控制](control/README.md) | 各区独立暂停 | 读回执受阻后漏单 | 去掉重复倒计时，每个区少 W 位 |
| [互连](fabric/README.md) | 东口独立优先级 | 同源多口同拍交付 | 来源与载荷合并编码，每口少一位 |
| [计算](compute/README.md) | 逐天线独立校相 | 同拍写入影响当前读数 | 消除分散的采样寄存器，集中抓取整帧 |

以控制工程为例，第 34 个事件后，`ready` 应为 0、实际 1。正确改稿通过全部 42 个事件、接线和 104 位逻辑寄存器预算。撤回后同一首差重现。先放 `project/`，再用各题的 `start/`（若有）覆盖。顶层和可改文件见 `case.json`，所有其他模块显式传给 `--lib`。按 `solution/` 中同名文件预览草稿。每题 `review.json` 均包含单一公开输入、接线预期和逻辑上限。两个行为正确但状态超限的重构起点应被拒绝，另一个重构起点由来源合同拒绝。

## 独立复验

在仓库根运行。宿主使用 Python 3.10+ 编排独立模型与计时，用 Linux bubblewrap 隔离原生命令。硬件复验需 Yosys 0.52、Icarus 12 与 vvp。给出两个解包程序的绝对路径。

```sh
python3 -B -m experiments.stage165 "$x"
python3 -B -m experiments.stage165 "$jit" --static-orc --hardware
```

每题先以只读工作副本在不挂载 Python 或仓库的环境中预览原故障、正确草稿、撤回和完整快照。静态程序再以 ORC 核对同一组输入。宿主独立模型在临时目录另验隐藏配置、路径、接口及状态。`--hardware` 对照双 RTL 与两级 RTLIL 综合前后，通用综合面积用组合单元和触发器数，最长路径用逻辑级数，不能据此给出器件频率。

## 盲测计时

[派题表](packets.py)按固定种子 165 打乱每轮的九题，交错两组顺序。每个编号只交给一个不继承历史的会话。每份限 15 分钟，最多三份稿。每次提交完整保存允许编辑的文件。公开成功即收卷，独立检查与公开检查分开记录。首次读取前和每稿交卷时用同一台机器的单调时钟计时；记录原生工具等待与原始响应字节，不把它们等同于模型时间或输入 token。

- **常规组**打开题目时看带行号的所有起始源码和原程序的实际首差或通过摘要。交稿后对该稿运行 `--sim` 或 `--events`、`wiring check` 和 `diff --json`，按相同的上限核对逻辑预算。
- **辅助组**打开同一题时用 `assist --review --compact --limit 64` 查指定引脚和局部上下文，查询计入总耗时。交稿后以同一快照、全部允许文件的 `--replace` 与 `--full` 核对相同的行为、接线和预算。原始机器响应与实际展示给会话的摘录分别计量。
- 两组均可补读文件和使用当前程序的 `explain`。记录每次补读的文件名与字节。重复源码字节只计同一文件、行号与文本完全一致的再次展示，含行号和换行，不含文件头。可见范围依任务约定限制，不能从计量推断会话内部实际使用了多少内容。

宿主在隔离题包外运行[独立计分](judge.py)。[记录器](trial.py)每次公开检查结束后单向发送题包编号、稿号和读题起点；计分器按原工程和封存稿重建，不向作答者返回任何内容。记录接收、开始、结束三刻，首份同时通过公开判据和独立行为、状态、结构检查的稿件按独立检查结束时间计。外部综合及多引擎联验单列，不能把后续重放算作独立作答。

```sh
p=$(mktemp -d)/packets
python3 -B -m experiments.stage165.packets create "$x" "$p"
python3 -B -m experiments.stage165.judge "$x" "$p" & judge=$!
# 看到 ready 后再派发 01～54，每个会话只进自己的编号目录。
# 所有会话结束后在宿主端执行：
printf 'finish\n' > "$p/notify"
wait "$judge"
python3 -B -m experiments.stage165.packets collect "$p" "$p/answers"
```

在编号目录中先执行 `python3 -B trial.py open`。只能修改 `draft/` 中题目指定的源码；按需运行 `python3 -B trial.py more 文件名.xum ...`、`python3 -B trial.py more public.jsonl` 或 `python3 -B trial.py explain 主题`。每份稿只用 `python3 -B trial.py submit` 提交。只根据退回的公开检查修正，不读其他目录、脚本、隐藏判据、其他答卷或外部工具。

## 收卷后复查

[原始记录](answers/attempts.jsonl)、[会话汇总](samples.csv)与[实际作答硬件结果](replayed.json)均已封存。用支持紧凑审阅的候选程序重建各稿原工程，逐稿对照两种公开检查，再核对编译与独立验收状态。同一题中只有源码逐字节相同时才共享离线复验，一次隐藏检查不会变成多份作答。硬件复验仅针对公开与独立判据均通过的作答。

```sh
python3 -B -m experiments.stage165.replay "$x" --samples "$p/samples.csv"
python3 -B -m experiments.stage165.replay "$jit" --static-orc --hardware --report "$p/replayed.json"
```

`attempts.jsonl` 每行一个会话；`at_ns`、`end_ns` 为各次操作相对读题的起止点。`samples.csv` 中 `first_compile` 指实际编译成功，`first_public` 指首稿通过公开检查，`first_verified` 还要求独立验收通过。`completed` 只计限时内完成全部上述条件的会话，超时和缺答仍保留。`elapsed_ns` 是第一份合格稿的独立验收结束时刻，`public_ns` 为最后一次公开检查结束时刻，`oracle_ns` 为末份稿的独立验收耗时。`visible_bytes` 含题干、显示的源码、补读与公开反馈；`tool_bytes` 是原生程序实际返回给宿主的输出字节，两者不相加。
