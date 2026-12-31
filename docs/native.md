# 第四阶段实验 · 从硬件 IR 到二态本机仿真

本机模型用[已检查的 Xumi 硬件图](ir.md)生成 C23，由 Clang 编译为进程内共享库。模型可复用，每批输入独立初始化。使用场景是确定值输入、已知复位条件、重复运行的大批量仿真。需要四态值、没有复位的寄存器、RAM、跨域队列或层次实例时，使用现有 RTL 回归。

## 运行与复查

在仓库根运行。单元测试只依赖 Python 3.10+ 标准库。完整验收与测量需要 Linux、支持 C23 `_BitInt` 和共享库链接的 Clang，以及 PATH 中的 `iverilog`、`vvp`。本轮使用 Python 3.14.4、Clang 21.1.8 和 Icarus 12.0。

```sh
python3 -m unittest experiments.syntax.test_native
python3 -m experiments.syntax.check_native
python3 -m experiments.syntax.measure_native --rounds 7 --repeats 8192 --json
```

[三种路径的计数器实测](native-benchmark.md)保留了 CPU 绑定、逐轮耗时、峰值内存和适用边界。4 位计数器复用同一组 96 拍激励时，解释执行的首个非复位结果等待最短。本机仿真冷启动较长，重复调用已加载模型、循环使用预打包输入时吞吐更高。该负载未测波形、逐事件 Python 调用或持续改代码重编译。当前实验通过 Clang 驱动生成本机代码，LLVM ORC 和 CIRCT Arc 仍待对照。

## 复用同一个模型

以下脚本检查两个周期。每拍先改变数据，再触发上升沿，最后回到空闲电平。第一个上升沿之前寄存器未初始化，所以输出轨迹的第一项为 `None`。

```python
from pathlib import Path

from experiments.syntax.frontend import compile_source
from experiments.syntax.native import Native, cycle_events

source = Path("examples/counter/next.xum").read_text()
design = compile_source(source)
model = Native(design)
events = cycle_events(design, [
    ({"rst": 1, "clear": 0, "enable": 1}, {"value": 0}),
    ({"rst": 0, "clear": 0, "enable": 1}, {"value": 1}),
])
model.check(model.prepare(events), repeats=100)
assert model.run(events) == [None, {"value": 0}, {"value": 0},
                             {"value": 0}, {"value": 1}, {"value": 1}]
```

- [`Native`](../experiments/syntax/native.py) 接收一份完成前端检查的单模块电路。创建模型时用临时目录编译并加载共享库，不保留跨进程缓存。修改电路后重新创建模型，旧模型的批次不能用于新模型。
- `prepare` 接受 `(完整输入字典, 期望输出字典或 None)` 事件序列。每个事件同时更新所有输入。`None` 表示跳过本次输出比较。输入与期望输出均检查端口集合、整数类型、非负性和位宽。每个端口从低到高拆成若干 64 位字。
- `cycle_events` 适配[原有独立向量](../experiments/syntax/suite.py)。组合电路每样本一个事件，同步单沿电路每样本三个事件。有沿前期望时从第二个样本开始比较，首个复位沿之前没有已知状态。锁存、双沿、异步复位和多个域需直接给出事件。
- `check` 在本机循环中逐事件核对所有指定输出。遇到首个差异立即报告批内事件号、信号、实际值、期望值和输入。事件号从 1 开始。空批次、缺少观测和非正重复次数均拒绝。`run` 返回所有事件的输出字典，包含检查时跳过的事件。状态尚未确定的起始段返回 `None`。

## 调度与边界

[代码生成器](../experiments/syntax/native_c.py)先复查 IR，再按依赖顺序计算具名组合绑定和下一状态表达式。每个临时量保留节点的无符号位宽。扩位加法和拼接先扩大操作数。切片先移位，再按结果位宽截取。当前支持端口与中间值最多 4096 位，超出即报 `E_TARGET`。

首个事件给出时钟初始电平。后续每个事件由相邻两份快照判断有效沿。各域先读取同一份旧状态并计算更新，全部提交后重新计算组合输出。同步复位只在有效沿起作用。`async_sync` 即使停钟也能断言，撤销后经过两个本地有效沿释放，第三个有效沿开始采样业务数据。透明锁存器在打开期间随每次输入变化更新，关闭后保持。所有事件都执行，不根据外部输出是否变化跳拍。

为避免把未初始化信号当成零，所有域必须在首次业务采样前完成复位初始化。同步域需要复位有效的采样沿，异步域需要复位断言。锁存器至少打开一次后才允许检查。这里的 `None` 只标记全局尚未初始化的前缀，不提供逐位 X/Z 传播。缺少复位的时钟域、层次实例、存储端口和 `channel` 均在生成前报 `E_TARGET`。例如[同钟正负沿分别采样](../examples/clocks/phases.xum)的两个无复位寄存器须留在四态 RTL 路径验证。

## 验收记录

[专项脚本](../experiments/syntax/check_native.py)使用相同独立期望验证正常行为和故障。时钟专项把针对相同事件生成的测试台另送 Icarus 运行。

| 范围 | 本轮结果 |
| --- | --- |
| 14 种电路 × 3 种语法 | 108 组配置，11,238 个向量，30,930 个输入事件，14,676 个指定输出观测点全部通过 |
| 上升沿、下降沿、双沿 | 三种各 259 个事件，穷举相邻半周期的复位、使能与数据，核对沿前保持和沿后更新 |
| 高低电平透明锁存器 | 每种 9 个事件，覆盖打开期间数据变化、关闭后保持和重新打开 |
| 双时钟 `sync_level` | 59 个事件，覆盖同时有效沿、漏采短脉冲、停钟异步复位和释放中断。交换源与目的块顺序后重复通过 |
| 进位与多字传输 | 1、8、33、65、129 位加法边界实测通过 |
| 模型复用 | 同一模型按 A、B、A 顺序执行，起始未知状态和结果均符合预期。其他模型的批次、空批次与无观测检查被拒绝 |
| 反例 | 流水线有效位提前一拍在事件 8 检出，仲裁授权接错在事件 5 检出，弹性缓冲在握手前提前清零数据在事件 31 检出 |

这些检查覆盖数字事件语义。两态模型不能据此证明四态等价、物理时序收敛或跨域亚稳态安全。
