# 512 位整帧跨时钟传输

从仓库根运行。输入与输出都是 `Frame`，八个测点各占 64 位。两个时钟分别属于采集域和显示域。传输只需标准库和一个 `xumi`。

```sh
d=experiments/stage143fifo
x=target/release/xumi
"$x" "$d/acquire.xum" --library-root stdlib --events "$d/short.jsonl"
```

换成启用 LLVM 的程序后，在末尾加 `--engine orc`。第 10 个事件接受一帧，第 14 个事件可见，第 16 个事件仍在等待，第 18 个事件完成交付。第一个测点的偏移为 −1，端口上是 56 位全 1，即十进制 72057594037927935；最后一个测点的通道号为 11，标签为 4。

## 复测三档帧宽

以下命令需要 Linux、Python 3.11+、bubblewrap、ldd、readelf、Yosys、Icarus Verilog 和 vvp。第三方工具由宿主检查器启动，隔离区里只提供传入的程序、基本运行库和输入。静态程序不挂载运行库。

```sh
jit=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
python3 -m experiments.stage143fifo "$x" --jit "$jit" --library-root stdlib
```

可将两个程序路径都设为同一个启用 LLVM 的程序。省略 `--jit` 时只检查默认解释器和硬件，不能据此判定 ORC 通过。硬件产物取自首个程序。每档输出一行 JSON，含交付与取消次数、换错字段后的首差以及四种输出的通用综合成本。

[预登记判据](plan.md) · [独立计数与整帧模型](oracle.py) · [电路](acquire.xum) · [复测入口](__main__.py)

仅需复测两个引擎和导出结果时，加 `--simulation-only` 跳过外部综合和回放；`--baseline` 可选，指定同平台上用于对照的原版程序路径。用当前程序生成三档正常工程和 512 位换错字段工程的 IR、两种 RTL 和两级 RTLIL，逐份与原版程序生成的同名产物比较，两次编译使用同一个显式标准库根。

```sh
old=target/through142/accepted/orc/kit/xumi
python3 -m experiments.stage143fifo "$jit" --jit "$jit" --simulation-only --baseline "$old"
```

常规硬件测试会先单独解析每种 RTL。将 RTLIL 或综合后的网表导出给 Icarus 前，以 Yosys `splitnets` 拆分内部多位连线，不拆分工程端口；对综合后的网表，拆分前后均核对端口、状态位、组合单元数及逻辑级数。复测完整硬件路径时不要加 `--simulation-only`。
