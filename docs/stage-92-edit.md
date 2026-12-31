# 第 92 阶段　PatchPipe 独立修改记录

**两份首稿均因题面采用保留词失败。统一更名后，两份答卷均通过 3,116 拍和 8 类故障的独立对照。** 这次记录说明两种写法都能完成同一项工作，无法判断哪一种更快。

## 原始记录与题面错误

候选库先在 `9f303f4d` 固定。[题面](../experiments/stage92/edit/task.md)、[模板](../experiments/stage92/edit/PatchPipe.xdl.in)和[独立预期](../experiments/stage92/edit/check.py)在 `a2d3499d` 一同冻结。两名 AI 从各自的空白上下文独立作答，使用同一模板和通用语法说明，分别手写和调用三个候选组件。两人都收到同一项更正确认，即将端口 `accept` 统一改为 `accept_data`。题面原件保持不动。

| 记录 | 手写运算与寄存器 | 复用 XRoundEven、XMaskMerge、XDelay |
| --- | --- | --- |
| 首稿和编译结果 | [源码](../experiments/stage92/edit/responses/manual/first.xdl)，[第 2 行第 50 列 E_NAME](../experiments/stage92/edit/responses/manual/first.log) | [源码](../experiments/stage92/edit/responses/usinglib/first.xdl)，[第 6 行第 50 列 E_NAME](../experiments/stage92/edit/responses/usinglib/first.log) |
| 更名处数 | 3 | 2 |
| 终稿和编译结果 | [源码](../experiments/stage92/edit/responses/manual/final.xdl)，[通过](../experiments/stage92/edit/responses/manual/final.log) | [源码](../experiments/stage92/edit/responses/usinglib/final.xdl)，[通过，有一条 NOTICE](../experiments/stage92/edit/responses/usinglib/final.log) |
| start 到 end，Unix 秒 | 1798526854 至 1798526905，相差 51 秒 | 1798526859 至 1798526910，相差 51 秒 |
| 作答者自测日志中带预期的样本 | 14,100 | 7,175 |

[归档核对](../experiments/stage92/edit/archive.py)按原始字节将两份首稿里的独立词 `accept` 更名，各自恰好得到第二稿和终稿。两份首次诊断都建议过这一拼法。二稿和终稿源码完全相同，编译输出只差来源文件名。六次编译日志用冻结库和复核程序均能逐字重放。复用版的 `XDelay[W=10,N=3]` 超出当时声明的 `W=8,N=2` 验证范围，编译与仿真均保留范围提示。

复用侧另有一次[自测激励格式失败](../experiments/stage92/edit/responses/usinglib/probe.log)。首行缺少 `inputs`，补上后[读入一个样本](../experiments/stage92/edit/responses/usinglib/probe2.log)，当时未给预期。两侧自测各自选用不同输入，不能相加为共同覆盖。原始三稿、编译日志、起止文件及附加自测记录见[归档](../experiments/stage92/edit/responses/)，提交 `68de5751`。大型自测输入和日志使用 gzip，[摘要表](../experiments/stage92/edit/record.json)按解压后的字节核对。自测脚本保留为文本，不在复核中执行。

两次起止记录均在十分钟限额内。没有独立的编写、等待和自测分段，没有 token 记录。每种写法仅有一份答卷，共用一次题面更正，无法由两个 51 秒推断效率相同、复用提速或人类编辑成本。首稿按实际结果计为失败，后续重放也不增加独立作答数。

## 独立预期与故障

[复测入口](../experiments/stage92/edit/__main__.py)只在生成的输入行里更名端口，保留冻结的沿前、沿后预期。按独立的整数商余数模型再核对一遍。两份终稿的解释器轨迹逐拍一致，包含首拍复位沿前空值，后续每拍沿前和全部沿后四个输出。3,116 拍按复位优先分为 7 拍复位、480 拍暂停、181 个空泡和 2,448 个有效采入。有效采入覆盖全部 1,024 个 10 位原码，其中全掩码实际采入 1,021 种。没有穷举原码、旧值、掩码与时序的全部组合。

[8 类故障](../experiments/stage92/edit/faults.py)在收卷后注入，每次只改一项意图。整数模型先预测首差，分别用两份改坏的实现对照冻结预期，检查退出状态、首差前输出行数、采样相位、信号和数值。两侧都得到下表的沿后首差，未混入成功提示。故障统计按独立行为计数，不能将两份答卷的 16 次注入算成 16 类问题。

| 故障 | 首个样本，从 1 起 | 信号 | 应得 | 实得 |
| --- | ---: | --- | ---: | ---: |
| 三级缩成两级 | 3 | valid | 0 | 1 |
| 反转变化标志 | 4 | changed | 1 | 0 |
| 反转余数标志 | 4 | inexact | 1 | 0 |
| 恰好一半一律向上 | 7 | word | 0 | 1 |
| 清除补码符号位 | 12 | word | 192 | 0 |
| 将空泡当成有效项 | 1,041 | valid | 0 | 1 |
| 忽略写入掩码 | 1,042 | word | 160 | 0 |
| 暂停时仍然推进 | 1,043 | word | 160 | 138 |

[冻结结果](../experiments/stage92/edit/results.json)和[替换回放](../experiments/stage92/edit/replacement.json)提交于 `0940052e`。后者仅把库里的 XMaskMerge 换成[同接口的新实现](../experiments/stage92/mask/optimization/std/XMaskMerge.xdl)。核对实际来源图中的三个模块摘要，手写版无导入。复用版第二稿与终稿的 Verilog 不再逐字等于历史日志，轨迹、提示和故障首差均保持一致。临时目录把所选库映射到原相对位置，便于逐字比较日志，具体实现按来源图摘要识别。这里没有独立作答者使用新版实现的证据，也未对这两份答卷做外部 RTL 或器件验收。

## 正式库替换核对

在 `634febb8` 增加[三套库对照](../experiments/stage92/edit/upgrade.py)。冻结实验库、仅替换 XMaskMerge 的副本、正式 [stdlib](../stdlib/) 都使用相同的两份原答卷和同一冻结预期。正式目录采用新版 [XMaskMerge（现名 mask_merge）](../stdlib/std/mask_merge.xum) 与 [XDelay（现名 delay）](../stdlib/std/delay.xum)，[XRoundEven（现名 round_even）](../stdlib/std/round_even.xum) 摘要未变。按来源图检查三个实际模块，只有新版掩码的副本不能通过完整替换检查。

复核时使用的两份程序分别为 `target/stage92/post/release/xdl` 和 `target/release/xdl`，SHA-256 前 16 位分别是 `00b635c7377456d1` 与 `b2cb48346dbcce65`。两份程序都重现旧归档，且显式传入收录修订 `e7146ae8` 的库得到同一份[联合回放结果](../experiments/stage92/edit/upgrade.json)。逐项比较实际特化参数、端口类型、方向、位宽、时钟域和复位，三套库一致。对每份答卷，3,116 拍、8 类故障的首差和原有提示均保持一致。复用侧第二稿及终稿的 Verilog 日志仍与历史原件不同。

本题中 `XDelay[W=10,N=3]` 的寄存器 stages 恒为 33 位。IR 的组合中间值 shifted 从 44 位降到 33 位。该项只证明本题特化下的中间位宽变化，不能推断 64、65 位单级 ORC 结果或综合收益。两次库替换均只计作回放。

## 从仓库根复测

下列命令按[第 92 阶段的独立检出步骤](stage-92.md#复测)在 `b661e4ba` 中运行，使用当时的 XDL 程序和 `.xdl` 库索引。

使用 Python 3.10+ 标准库。第一条只离线查归档和判据，第二条默认使用冻结实验库和 `target/release/xdl`，并核对历史编译输出和归档结果。第三条联合比较三套库，最后一套取正式目录。均可用 `--compiler` 覆盖复测程序路径，离线检查除外。

```sh
python3 -m unittest experiments.stage92.edit.test_edit
python3 -m experiments.stage92.edit
old=$(mktemp -d)
git archive e7146ae8 stdlib | tar -x -C "$old"
python3 -m experiments.stage92.edit.upgrade --library-root "$old/stdlib"
```

单独重放正式目录可用 `python3 -m experiments.stage92.edit --library-root "$old/stdlib"`。只替换 XMaskMerge 时，以下命令在临时根复制冻结索引再替换单个文件，不影响工作树。

```sh
work=$(mktemp -d)
cp -R experiments/stage92/candidate/std "$work/"
cp experiments/stage92/mask/optimization/std/XMaskMerge.xdl "$work/std/"
python3 -m experiments.stage92.edit --library-root "$work" --report "$work/replay.json"
cmp "$work/replay.json" experiments/stage92/edit/replacement.json
```
