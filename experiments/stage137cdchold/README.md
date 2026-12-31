# 两地查询凭证与过磅通知

从仓库根运行，`x` 指向支持具名异步 FIFO 的普通版 `xumi`。短例只需这个程序。近端上升沿申请，远端下降沿盖章并退回原凭证，回复队满时暂停接单。

```sh
x=target/release/xumi
d=experiments/stage137cdchold
"$x" "$d/typed.xum" --events "$d/lookup.jsonl"
"$x" "$d/typed.xum" -P D=8 --emit sv
```

完整复测使用 Linux、Python 3.10+ 标准库、bubblewrap、Icarus Verilog 12 和 Yosys 0.52。宿主生成激励、调用外部工具并核对结果；`xumi` 在隔离环境中只得到源文件、事件和系统运行库。计时另用 Linux 的 `/proc`。

```sh
python3 -m experiments.stage137cdchold "$x" /tmp/lookup.json
python3 -m experiments.stage137cdchold.measure "$x" /tmp/lookup.csv
```

- [预登记](plan.md)和[原始题面](edit/task.md)分别给出迁移与独立修改条件。`edit/{plain,typed}/notify.xum` 是起点，`first.xum` 为两份一次成稿的作答。
- [独立模型](oracle.py)按队列跟踪传输；每步一条建立输入的事件与一条触发有效沿的事件。固定短例为 D=2 时前 30 个事件，不代替完整回放。
- 复测先对照独立预期，再比较常驻和干净构建的硬件 IR、四份产物、事件轨迹，检查头部和可见数据的具名布局。D=2 另注入错型、换序、来源互换和漏反压故障，再恢复；每个参数分别跑四种产物综合前后。用 `synth -flatten -noabc` 统计通用单元，剔除 `$scopeinfo`。
- [原始结果](results.json)、[时间样本](samples.csv)及[结论](../../docs/stage-137-cdc-hold.md)。计时第 0 对为首次请求，后 101 对交替更改深度。计时脚本不改变电路和实验结论。
