# 512 位整帧跨时钟传输

从仓库根运行。输入与输出都是 `Frame`，八个测点各占 64 位。两个时钟分别属于采集域和显示域。传输只需标准库和一个 `xdl`。

```sh
d=experiments/stage143fifo
x=target/release/xdl
"$x" "$d/acquire.xdl" --library-root stdlib --events "$d/short.jsonl"
```

换成启用 LLVM 的程序后，在末尾加 `--engine orc`。第 10 个事件接受一帧，第 14 个事件可见，第 16 个事件仍在等待，第 18 个事件完成交付。第一个测点的偏移为 −1，端口上是 56 位全 1，即十进制 72057594037927935；最后一个测点的通道号为 11，标签为 4。

## 复测三档帧宽

以下命令需要 Linux、Python 3.11+、bubblewrap、ldd、readelf、Yosys、Icarus Verilog 和 vvp。第三方工具由宿主检查器启动，隔离区里只提供传入的程序、基本运行库和输入。静态程序不挂载运行库。

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xdl
python3 -m experiments.stage143fifo "$x" --jit "$jit" --library-root stdlib
```

可将两个程序路径都设为同一个启用 LLVM 的程序。省略 `--jit` 时只检查默认解释器和硬件，不能据此判定 ORC 通过。硬件产物取自首个程序。每档输出一行 JSON，含交付与取消次数、换错字段后的首差以及四种输出的通用综合成本。

[预登记判据](plan.md) · [独立计数与整帧模型](oracle.py) · [电路](acquire.xdl) · [复测入口](__main__.py)
