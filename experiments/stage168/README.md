# 交付末项，才能换源

`frame` 把五路连续样本帧合并到一个输出，帧尾同时给出整帧和（8 位回绕）。在第 4 拍交付第 4 路的非尾项后，其他路已有请求，第 5 拍仍空一个周期等原来的源。到第 8 拍交付尾项，下一笔才能换到第 0 路。

```sh
x=target/release/xdl
d=experiments/stage168
"$x" "$d/frame.xdl" --library-root "$d/lib" --sim "$d/short.jsonl"
"$x" "$d/writeback.xdl" --library-root "$d/lib" --emit sv
```

[试用组件](lib/trial/group_arbiter.xdl)从独立根 `trial.packet` 导入。调用方传入自己的 `array Lanes[N]: T`，按低位到高位给 N 路数据，`src.valid`、`last`、`grant`、`src.ready` 各一位对应一路。输入握手前保持有效、数据与末项标志，空拍可以出现在同一组两次交付之间。[写回](writeback.xdl)传入带地址的记录，每次握手就写一次，末项标志不参与地址译码。

```xdl
inst merge = packet.group_arbiter[T = Write, N = N](
    clk = clk, rst = rst, src.valid = valid, src.data = writes, dst.ready = take, last = last)
```

`grant` 是当前有效的独热选择，组内空拍时为零。同步高复位取消未完成组；复位沿前的引脚值不能算成交付。没有超时抢占，不能用于来源可能永久漏报末项而又要求其他请求继续的场合。若每笔可独立轮转，用正式的 [std.stream.arbitrate](../../stdlib/std/stream/arbitrate.xdl)。

## 看逐项轮转在哪一拍换错

从仓库根执行。[两路输入](first.jsonl)中先受阻的第 1 路交付第一项之后，手写和试用版保持第 1 路。最后一条命令预期失败：逐项轮转在第 3 拍沿后将 `ready` 从应有的 2 变成 1。

```sh
set -- -P N=2 -P W=4 --sim "$d/first.jsonl"
"$x" "$d/plain/frame.xdl" "$@"
"$x" "$d/frame.xdl" --library-root "$d/lib" "$@"
"$x" "$d/item/frame.xdl" --library-root stdlib "$@"
```

## 联合复验

宿主使用 Python 3.10+、Linux bubblewrap、Icarus 12 和 Yosys 0.52。设置 `x` 和 `jit` 为默认版、静态 ORC 版的程序路径，并提供对应正式库。脚本不依赖生成的参考代码；独立[发送者与调度模型](oracle.py)只接收工程名、参数和服务方式。

```sh
python3 -B -m experiments.stage168 "$x" --jit "$jit" --stdlib stdlib > /tmp/stage168.json
cmp /tmp/stage168.json experiments/stage168/results.json
```

- 仅开发时可用 `--simulation-only` 跳过外部硬件回放，或省略 `--jit` 跳过 ORC。这两种情况不比较完整报告。
- `plain` 是各工程手写的整组轮询，`group` 调用试用组件，`item` 是逐项轮换。前两种使用同一输入和预期。逐项版按独立服务次序更新激励，不能按总交付数判断谁更快。另用 `tails` 让每个有效项都是末项，再按完全相同的激励和预期对照 `group` 与 `item`。
- 隔离环境只挂载显式文件和所需系统库。对照首错、修复、热改参、重复请求与四种输出的综合前后回放。第三、四轮的入口见[独立任务](hold/README.md)。详见[预登记](plan.md)和[选择与硬件代价](../../docs/stage-168.md)。
