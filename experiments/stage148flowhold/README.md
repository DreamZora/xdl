# 标签装箱保留工程

用原生程序运行三项进、两项出的[手写模块](plain/carton.xum)。首拍复位，第二拍将字节标签 0、8、1 一起投入，输出低两项、掩码 3，余下的 1 等到下一箱；第三拍接走两项，露出最后一项并给出掩码 1。

```sh
target/release/xumi experiments/stage148flowhold/plain/carton.xum --sim - <<'JSON'
{"inputs":{"rst":1,"vi":0,"di":0,"keep":0,"finish":0,"ro":1},"expect":{"ri":1,"vo":0,"items":0,"present":0,"end_box":0,"amount":0}}
{"inputs":{"rst":0,"vi":1,"di":67584,"keep":7,"finish":1,"ro":1},"expect":{"ri":0,"vo":1,"items":2048,"present":3,"end_box":0,"amount":0}}
{"inputs":{"rst":0,"vi":0,"di":0,"keep":0,"finish":0,"ro":1},"expect":{"ri":1,"vo":1,"items":1,"present":1,"end_box":1,"amount":0}}
JSON
```

[预登记](plan.md) · [逐项参考模型](oracle.py) · [独立修改题](TASK.md)

## 尾组交付、故障和两份修改稿

从仓库根执行。使用 Linux x86-64、宿主 Python 3.10+ 标准库、bubblewrap、Yosys 0.52、Icarus Verilog 12.0 和 vvp。普通程序检查解释器，静态版增加 ORC。每次在空目录只挂载程序和当前输入，普通版另有系统基础库。硬件工具在宿主单独运行。

```sh
# 试用根，默认 experiments/stage148flow/lib
python3 -B -m experiments.stage148flowhold target/release/xumi
# 正式根复验；静态程序不需要系统运行库
python3 -B -m experiments.stage148flowhold "$jit" --static-orc --library-root stdlib --simulation-only
```

可用 `--trial-root DIR` 指定含 `trial/flows.xum` 的试用根。`--library-root DIR` 仅对临时副本切换为 `import std.stream as flows`，检查实际 `boxes` 实例。`--simulation-only` 跳过外部综合与 RTL 回放。完整复测输出 15 行，按 `arm`、`summary`（是否为修改稿）和输入输出项数区分。[逐项结果](results.json)中的 `plain` 是冻结手写版，`typed` 是[调用版本](typed/carton.xum)，`equal` 为只改手写容量后的附加对照，不计作独立答卷。[报告](../../docs/stage-148-flow-hold.md)说明掩码子集与成本差异。
