# 同一拍两笔读完成，怎样从一条链路取出

两个源分别观察 [寄存器窗口](../fabric/README.md) 的成功读完成，按 `{绝对字节地址, 读数据}` 形成 64 位记录，地址在高位。两路各有一个 [`std.stream.slot`](../../../stdlib/std/stream/slot.xum)，再用[第 148 阶段的仲裁器](../../stage148arb/README.md)轮选。使用冻结试用根 `33ec2e65`，不把它打进标准库。

从仓库根运行。用 `wiring check` 指定物理上同一段电路的两个不同入口，各自检查无竞争时的时延、背压容量与正反接线。第三条命令示范两个窗口同时完成的路径。

```sh
x=target/release/xumi
d=experiments/stage151/tap
set -- "$d/audit.xum" --library-root stdlib --library-root experiments/stage148arb/lib
"$x" wiring check "$d/left.json" "$@"
"$x" wiring check "$d/right.json" "$@"
"$x" "$@" --sim "$d/short.jsonl"
```

第 4 拍，两笔同时入槽；第 5 拍交付地址 0x1004 的 49，第 6 拍停顿，第 7 拍交付地址 0x4004 的 50。单入口条件下的 1 拍时延不代表有竞争时也能在下一拍交付。

观察器不能改变原总线的等待时间。协议源若能等待，应在未就绪时保持记录到实际接收。若像本例一样只被动采集完成脉冲，看到 `lost=1` 就必须判定观测不全；它保持到下次同步复位。无源码脚本参与用户设计，短测只需显式传入两个库根。

完整验收用 Python 3.10+ 和 bubblewrap，静态版可选。先核对互连实际引脚，再用其中的读完成驱动独立的观察器模型与电路。去掉 `--simulation-only` 另需 Yosys 和 Icarus，重放观察器的四种硬件输出；互连的硬件回放另见[互连复测](../fabric/README.md)。

```sh
python3 -m experiments.stage151.tap "$x" --jit "$jit" --simulation-only
```
