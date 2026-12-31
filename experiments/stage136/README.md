# 第 136 阶段：双入口记录器的载荷迁移

两份数据同为 165。A 带标签 43 和错误标志，B 带标签 12 和尾标。它们同时进入两路缓存，经过仲裁、流水、异步 FIFO 和目的端存储。先查 A 在接收端停顿时是否稳定，再查 B 有没有串用 A 的标志。从仓库根运行，下面只需已有的 `xumi`：

```sh
d=experiments/stage136/xumi
target/release/xumi "$d/after/Trial.xum" --events "$d/pair.jsonl"
target/release/xumi "$d/after/Trial.xum" --emit sv
```

[23 个事件](xumi/pair.jsonl)的第 17 个事件首次看见 A，第 21 个事件看见 B，第 23 个事件全部输出字段归零。若把 [目的端](xumi/after/Trial.xum)的 `bit_at(link.data, 1)` 和 `bit_at(link.data, 0)` 互换，编译仍通过，原生回放在事件 17 报 `E_MISMATCH`。

## 从四份源码重新生成和比较

[题面和时序](CONTRACT.md)相同。每种语言的 `before` 是独立实现的单字段起点，`after` 是相应作答，不依赖工程外的源码库。以下是研发台架，Python 3.10+ 仅负责组织命令、提供共同输入和独立预期。完整复测需要：

- 按第 94 阶段说明准备 [Chisel 7.17.0 + firtool 1.162.0](../stage94/chisel/README.md)、[SpinalHDL 1.15.1](../stage94/spinal/README.md) 和 [Veryl 0.23.0](../stage94/veryl/README.md)，以及 JDK 21。`TOOLS94` 默认为仓库的 `target/stage94`，可指向已有缓存的绝对路径。
- Icarus Verilog 12.0、Yosys 0.52、nextpnr-ice40 0.9-3、IceStorm 的 `icepack`、`iceunpack`、`icebox_vlog`。需要 HX8K 数据库和完整的 Yosys `ice40/cells_sim.v`；若安装根不在 `/usr`，设置 `XUMI_ICE_ROOT` 为含 `share/{yosys,nextpnr}` 的目录，并安装 bubblewrap。

各次运行传入尚不存在的输出目录。只核对解包程序时，在第一条命令末尾加 `--language xumi`，无需上述三种语言缓存和 JDK。

```sh
python3 -m experiments.stage136 target/stage136/run --compiler target/release/xumi
target/release/xumi experiments/stage136/xumi/after/Trial.xum \
  --events target/stage136/run/xumi/after/events.jsonl
```

- [联合台架](__main__.py)先测源码故障，再从正确源码重建，复查实际引脚和两域的全部沿前、沿后值。每种语言、每版均使用同一组 120 个公开步和 3,000 个保留步；保留题已公开，重跑只计回归。输出根的 `report.json` 汇总首差和硬件，失败时查看具体语言和版本目录里的 `build.log`、SV、激励或布线报告。
- [参考模型](oracle.py)用绝对交付次数、两级可见历史和有序队列代替有限位宽指针。输入在等待时保持，复位清队列，结束时排空。每项[引脚故障](FAULTS.md)保持正常预期，再将错误输入单独送入模型预测首差。用同一仿真程序恢复正确输入。引脚注错的步号仅在保留轨迹中计数，从 0 开始。
- [器件检查](device.py)对 HX8K-CT256 固定公共引脚，分别检查通用综合、HX 映射、三种子布线和种子 41 的布线网表与位流回读。每个版本保留 `board.pcf`、`route-*.json`、`chip.bin`、`chip.v` 和回放输入。解码时仅将标量命名为同一引脚的单元素向量，避免解码器重复声明同名标量输出和寄存器。

## 验证记录重排不会改动引脚含义

[Xumi 整帧写法](xumi/framed/Trial.xum)与冻结的 `after` 使用相同引脚。只交换记录中的两项声明后，原稿继续按旧位号读，整帧版按新声明恢复。先跑 23 个事件，再用 Xumi 与 SV 比较完整轨迹：

```sh
d=experiments/stage136/xumi
target/release/xumi "$d/framed/Trial.xum" --events "$d/pair.jsonl"
python3 -m experiments.stage136.framed target/stage136/framed --compiler target/release/xumi
```

输出目录须不存在。`report.json` 中 `after.reordered` 保留首差，`framed.reordered` 给出通过的事件和步数。硬件列使用 `after` 和 `framed` 各自原始顺序的布线结果，重排故障只复核解释与 SV。

## 单列标签宽度的机械改参

选两个不同物理核，避免并行计时。下例在 Linux 使用 `taskset` 和 `timeout`：

```sh
timeout 150 taskset -c 10,12 python3 -m experiments.stage136.warm \
  target/stage136/params --compiler target/release/xumi
```

[计时程序](warm.py)在输出目录参数化四份作答的副本。首个 6 位请求后，交错做 11 对 5→6 位请求，每轮轮换语言起点。5 位版的输入与预期都只保留标签低 5 位。每次从新生成的 SV 核对 3,120 步，比较 Xumi 会话与 CLI 的实际 SV。`samples.csv` 的第 0 轮为首请求，`generate_us` 到 SV 写出，`checked_us` 到 Icarus 编译并完整回放结束。常驻 Scala 不重编类，Chisel 每次仍调用 firtool；Xumi 的 CLI 和 Veryl 每次重启，`xumi-v1` 用同一个常驻进程。

[实测与解释](../../docs/stage-136-compare.md) · [合并版硬件与冷启动](results/merged-hardware.csv) · [逐次改参](results/merged-warm.csv) · [首次硬件对照](results/hardware.csv) · [首次改参](results/warm.csv)

## 第 137 阶段：直接跨域传递记录

[类型化记录器](xumi/typed/Trial.xum)只在标量引脚构造或拆开记录。需要支持具名异步 FIFO 和整体复位的开发版。在仓库根复跑两笔同值、不同标志的传输，另查 FIFO 内部是否仍是约定的 16 位布局：

```sh
d=experiments/stage136/xumi
target/release/xumi "$d/typed/Trial.xum" --events "$d/pair.jsonl"
target/release/xumi memory "$d/typed/Trial.xum" --check "$d/typed/link.json"
```

完整复验用上面的 Icarus、Yosys 与 HX8K 工具，不需要其他三种语言或 JDK：

```sh
python3 -m experiments.stage136.typed target/stage137/recorder --compiler target/release/xumi
```

输出目录须不存在。[复验器](typed.py)重建 `after` 和 `typed`，各自在原布局做完整器件回放，再交换两个标志位的声明顺序。新版本引脚行为应保持一致，旧的内部布局合同则必须报 `mismatch`。详见[结果与检查边界](../../docs/stage-137-recorder.md)。
