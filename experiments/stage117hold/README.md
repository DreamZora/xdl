# 两种配对后仲裁的独立任务

[双源测量站](station/using.xum)在库版中使用一次 `join`、一次 `merge` 和已有的 `std.flow.broadcast`。如果要复用这个例子，先在仓库根准备开发版 `xumi`，指定两个根：

```sh
target/release/xumi experiments/stage117hold/station/using.xum \
  --library-root experiments/stage117/lib --library-root stdlib --emit sv
```

默认的组合宽度会在广播实例出现 `N_UNVERIFIED_PARAMS`，不影响输出。复测使用冻结于 `f1feaedc` 的试用库，不按正式根的后续改动改写修改题答案。普通 Xumi 编译无需 Python。

## 在仓库根复测

用 `90e451d3` 的默认 release 程序得到[归档](results.json)。验收依赖 Python 3.11+、Yosys、Icarus、vvp、nextpnr-ice40 及 HX8K 器件与原始模型。工具不在默认位置时按[同一套 HX8K 流程](../stage108hold/README.md#重放)设置 `XUMI_ICE_ROOT`、PATH 和 bubblewrap。对比硬件代价请使用相同的工具版本。

```sh
cargo build --locked --release --bin xumi
python3 -B -m experiments.stage117hold target/release/xumi >target/receipt-117.json
cmp experiments/stage117hold/results.json target/receipt-117.json
```

- [预登记](../engineering/README.md) `9985029e` 早于候选冻结。详细输入和判据在冻结后由未参与设计的会话独立编写，未反馈给设计者。先在本机隔离[参考模型](oracle.py)、注错位置和验收输入，再交错发出直接版、库版的独立修改题。题目及首稿在交卷后公开于 `64e44352`。
- 两份新的默认设置会话只获准读取同一[题面](edit/TASK.md)、[语法页](edit/notes.md)、[初始文件](edit/scheduler.xum)和各自的[直写](edit/plain.md)或[库](edit/library.md)附页。每份限时 15 分钟，首次公开检查为默认参数生成 IR；若失败只反馈相应公开诊断，最多两轮修复。通过即收卷，隐藏判据不用于调试。发题前与文件落盘的[时刻](answers/times.json)来自同一系统钟，单位纳秒。
- [判据](oracle.py)为每个未被接受的输入保留数据。按未决槽、上次交付顺序和受阻来源决定下一个服务对象，不参考候选信号产生输入。第一个有效复位起每拍核对上升沿前后。两题的普通输入 `active` 均始终等于 `!rst`，提供组合屏蔽；这不是库组件自带的保证。未要求该约束失效时的行为。
- [运行器](__main__.py)检查解释、四格式综合前后回放、端口、环路及同参数 SV 的器件数字模型。故障只通过原生解释器定位首差，随后恢复并重放。另对带唯一编号的测量站重建每路签收清单；两份屏蔽对照在临时库副本中执行，均不改变原答案。结果见[第 117 阶段独立报告](../../docs/stage-117-hold.md)。
