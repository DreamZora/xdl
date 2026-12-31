# 共享线路编码器：同一包不能换源

`words` 的最低四位属于 0 号源。每笔从最低位开始编码，0 翻转电平，1 保持。沿前 `accepted` 决定是否发出四位 `levels`；沿后 `phase` 给出下一笔的起始电平。源须保持受阻的字与标记。同步复位时调用方同时令 `online=0`。

用[续段题](TASK.md)的组件首稿查看八拍公开输入：

```sh
d=experiments/stage168/independent
x=target/release/xumi
"$x" "$d/answers/library/1/encoder.xdl" --library-root experiments/stage168/lib --sim "$d/public.jsonl"
```

第 2 拍 0 号源送 7，线路从低翻到高，沿前 `levels=8`，沿后 `phase=1`。换成[原版](library/encoder.xum)，它把续段当成包尾，等待结束许可，沿前 `accepted` 应为 1、实际为 0。[手写版](plain/encoder.xum)不用库根。

## 复查独立判据与硬件

从仓库根运行，`x`、`jit` 分别指定同修订的默认、静态 ORC 程序。宿主需要 Linux x86-64、Python 3.10+、bubblewrap、Yosys 0.52、Icarus Verilog 12.0 和 vvp。只验题用第一条，完整复测已包含验题。

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -B -m experiments.stage168.independent.preflight "$x"
out=$(mktemp -d)
python3 -B -m experiments.stage168.independent "$x" "$jit" > "$out/results.jsonl"
cmp "$out/results.jsonl" "$d/results.jsonl"
```

[验题](preflight.py)对比起点、允许区内的参考修改和可编译的错稿。[独立模型](oracle.py)另生成两路和五路输入，按发送次序逐位编码并反向解码。[复测](__main__.py)复用既有隔离器与硬件回放，不加载旧保留题的电路或激励。检查两种引擎、缺库拒绝及恢复、四种输出综合前后和注错首差。[八行结果](results.jsonl)按轮次、路数、写法各一行。首差为从 1 起的拍号、相位、信号、预期值、实际值。

五路另按[共用 HX8K 台架](../../through172/physical/README.md)安装 nextpnr-ice40、IceStorm 和 iCE40 数字模型，使用 Python 3.11+。输出目录须不存在：

```sh
python3 -B -m experiments.stage168.independent.physical "$x" "$out/device"
```

[器件复测](physical.py)按相同引脚与输入检查四份电路。见 `$out/device/report.json` 和各电路种子目录内的 `timing.json`、`placed.trace`、`decoded.trace`。对照[记录值](physical.json)、[预登记](plan.md)与[验收结论](../../../docs/stage-168-independent.md)。
