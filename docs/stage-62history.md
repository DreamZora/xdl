# 62c 输入滤波中的参数化历史

**这个工程优先用[移位寄存器](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62history/packed/Filter.xdl)。** 每次采样都要读取整段历史来判断新值能否被接受。用一个定宽字直接比较，位宽随深度变化。保留独立的输出寄存器。无需新的状态语法。[工程判据](../experiments/stage62history/README.md)与源码由 `41bc4378` 固定，[实测程序](../experiments/stage62history/__main__.py)与[结果](../experiments/stage62history/results.json)见 `6735dd58`。

## 输入何时改变输出

`raw` 已同步到 `clk`。在每个下降沿，先检查低有效同步复位 `rst_n`。复位清零历史与输出，优先于采样。未复位且 `sample=1` 时采样一次，连续 N 次同值才更新 `stable`，N 为 2～5。其余下降沿暂停，停顿间的原始输入变化既不计数也不打断连续性。

例如初值为零且 N=3，连续两次采到 1，停一次且此时输入为 0，恢复采样又得到 1。输出在第四个下降沿后才变成 1。一拍噪声不能撤销已经接受的状态。本例未处理异步引脚和亚稳态。[XDelay](../experiments/stdlib/std/XDelay.xum)按上升沿推进、同步高复位，且只给出末项与有效位，无法直接提供这里的整段历史和时钟语义。

| 写法 | 展开后的逻辑状态 | 源码与观察位置 |
| --- | --- | --- |
| [显式寄存器](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62history/explicit/Filter.xdl) | 总是 5 位 | 20 行，`a` 至 `d` 逐级命名。支持更大 N 要同时补声明、更新、拼接与范围限制 |
| [定宽移位](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62history/packed/Filter.xdl) | 2 个寄存器共 N 位 | 14 行，`history[0]` 保存最近样本。查看历史需按位定位，排查时须确认移位方向 |
| [生成实例](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62history/generated/Filter.xdl) | N 位，含 N−1 个独立 [Tap](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage62history/generated/Tap.xdl) | 顶层 21 行，子模块 7 行，共 2 份定义。每级可按实例观察，且要重新拼接各级输出供比较 |

状态量按实际实例累加。行数包含注释，仅供定位。这三种写法都要在当前下降沿使用 N−1 个旧样本和本次输入共同判定。生成版中首个 `prefix` 要用 `repeat(tap[i].q, 1)`，使单个 `bit` 在 N=2 时与右侧的 `uint[1]` 同型。直接使用 `tap[i].q` 在该边界报 `E_TYPE`。最初将 `let` 放在 `next` 之后也触发了 `E_SYNTAX`。这些是编写期间的诊断，不计入下表的电路故障。

## 行为与资源

[独立预期](../experiments/stage62history/__init__.py)只存最近候选值、连续计数和已接受值。先暂停一次，再在仍暂停时复位。前五个事件输出未知，第六个事件为复位下降沿，输出变为零。随后先采 N 个相同值建立旧输出，再枚举 N−1 个历史位、8 组新控制与数据，分别用连续 0 和连续 1 继续采样到历史移出。另在高、低电平停钟时扰动控制和数据。离线用独立的历史队列重建每个已到达的旧状态与输入组合。

| N | 旧输出与历史 × 8 组输入 | 每种写法事件数 | 每份综合触发器 | 每份组合单元 |
| ---: | ---: | ---: | ---: | ---: |
| 2 | 32 | 1,288 | 2 | 2 |
| 3 | 64 | 4,104 | 3 | 4 |
| 4 | 128 | 11,272 | 4 | 6 |
| 5 | 256 | 28,680 | 5 | 8 |

每种写法均用 Xumi 解释器的已知位掩码和[独立测试台](../experiments/stage62history/probe.v)检查。四份导出为 Verilog、SystemVerilog、字级与门级 RTLIL。两份 RTLIL 先由 Yosys 转写 Verilog 后仿真。四种输出在通用综合前后全部匹配。按一次输入事件计，各深度合计 45,344 项。这里的历史状态只含对当前 N 有影响的位，未枚举显式版所有无用高位。未证明任意长序列等价。

Yosys 展平后，四种输出和三种写法均得到表内资源，显式声明中多余的历史位全部消除。检查实际 `$_SDFFE_NN0P_` 单元的时钟、复位与极性，排除层次标记。此结果限于被测版本和通用网表，未测器件面积、布局或时序。

## 故障与边界

N=1、6 的六种参数组合全部以 `E_CONSTRAINT` 拒绝。N=5 时，对三种写法各注入四种错误，解释器与实际导出的 Verilog 均重现首差，下表按事件编号从 1 开始。错误版本未再综合。

| 故障 | 显式 | 移位 | 子实例 |
| --- | ---: | ---: | ---: |
| 改用上升沿 | 4 | 4 | 4 |
| 复位误为高有效 | 2 | 2 | 2 |
| 暂停时误允许更新已接受值 | 14,046 | 14,046 | 14,046 |
| 最老一级跳接、移位使能取反或各级直读当前值 | 118 | 902 | 110 |

如果只观察复位和正常连续采样，第三行错误可能一直未被触发。其余三种历史故障使用不同的改动，首差不用于比较写法优劣。

## 从仓库根复测

本轮使用默认 Xumi release、Icarus 12.0、Yosys 0.52。两次完整重建一致。重建对照允许更换编译器程序摘要，其他字段须相同。

```sh
python3 -m unittest discover -s experiments/stage62history -t .
work=$(mktemp -d)
python3 -m experiments.stage62history --compiler target/release/xumi --out "$work/run" --compare
```
