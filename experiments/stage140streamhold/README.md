# 跨域字节日志

`journal` 每三个字节组一项，跨过两格异步队列后再拆开。库的接入仅需要一个显式根：

```sh
x=target/release/xumi
d=experiments/stage140streamhold
"$x" "$d/typed/journal.xum" --library-root experiments/stage140stream/lib --emit sv
```

`source_word`、`target_word` 是跨域队列两侧的宽口。首字节在低位。发送端 `sealed` 表示整组已凑齐，`stored` 是队列的就绪，两者在 `tx` 上升沿同时为 1 才入队。接收端 `posted` 表示队首可读；最终交付按 `rx` 上升沿的 `valid & take` 计。两域共用异步高有效复位。

## 重放第三、四轮

从仓库根运行，需要 Python 3.10+、Yosys、Icarus Verilog 和 vvp。脚本输出 12 行 JSON，每行列出一个参数组合、收发和取消计数、四种输出的综合成本。

```sh
python3 -B -m experiments.stage140streamhold "$x"
# 正式收录后，改用给定标准库检查相同任务
python3 -B -m experiments.stage140streamhold "$x" --std stdlib
```

第一条保留原始导入；第二条只在临时目录把 `import trial.stream` 切换为 `import std.stream`。注错只改临时副本。每次先查实际展开的三个实例，再用[独立模型](oracle.py)生成包含逐事件预期的输入，分别检查普通和已知位路径、四种输出综合前后。行为故障另外要求解释器及全部硬件路径在同一事件报出相同引脚和数值。

[登记与判据](plan.md) · [维护任务](TASK.md) · [实测与取舍](../../docs/stage-140-stream-hold.md)
