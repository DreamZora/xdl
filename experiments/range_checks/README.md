# 12c 范围与精度验收登记

按[路线图](../../docs/roadmap.md#第-12-至-18-阶段执行顺序)审查 F16、F07。基准为 `f3d6050` 的正式语法与 `--emit ir`，只读图，不启用历史补丁。沿用[第三轮冻结工程](../round3/scaling/README.md)作回归。工具目标是从一个绑定、输出或下一状态表达式核对给定前提下的数值、目标位宽与误差，工程负责声明符号、合法状态、取偶和有意回绕。精度检查用整数或精确分数。

## 输入与判据

| 公开输入 | 预期与反例 |
| --- | --- |
| [Strip](../round3/scaling/Strip.xum) W=4、5 | 相位 0～9 与 256 种输入交叉。令有符号字节为 x，三段分子为 x−3、3x、4x+2。各段一起为 −510～510，除以 4 就近取偶得 −128～128，9 位安全。末段相位 9、输入 127 时 510 得 128，8 位译为 −128。−510 得 −128。显式限幅后为 −128～127 |
| Strip 寻址与相位 | 15+5=20 在 4 位回到 4，在 5 位为 20。仅调用者声明后标为有意回绕。仅给 0～9 的合法相位时，前进或暂停都在 0～9。放宽到全部四位时，15 前进得到 16 |
| [Counter](../../examples/counter/next.xum) W=4 | 当前值、清零、使能共 64 种。清零优先，暂停保持。只有 15 加 1 发生回绕，是否有意须分别检查。使能优先的错写要有确切反例 |
| [FixedPipe](../../examples/dsp/FixedPipe.xum) 与 [Mul8](../../examples/mac/Mul8.xum) | 任意 17 位寄存器除以 128 取偶时，65,471 得 511，65,472 得 512，存入十位为 −512。乘加上下界 −49,024～49,151 时应安全。跨实例的 `total` 无法直接复核，返回未知 |
| [Quant](../../examples/conv/Quant.xum) | 完整 INT32 乘八种通道编码超过枚举预算，必须为未知。零偏置通道输入 −128 得 −2，查负半值。不得把局部安全推广到整个接口 |

[已有独立激励](../round3/scaling/oracle.py)与手算的计数边界作对照。临时改写 Strip 的符号扩展、取偶优先级、截掉饱和，分别检查负输入、负半值和正溢出。对照正式解释器和 Strip、Counter 四种输出的综合前后轨迹。分析不能改动 IR 或四种输出。保留原错误定位与前提。额外检查无效前提、缺少目标、错误宽度、未知运算、中间回绕、超过预算，任何未证明结论都不能计入安全。

## 复测入口

[工具用法与实测边界](../../docs/stage-12c-ranges.md) · [逐项记录](results.json)

从仓库根运行。单测和离线工具用 Python 3.10+ 标准库。工程回归用当前 Rust release、Icarus 与 Yosys。

```sh
python3 -m unittest discover -s experiments/range_checks -t .
cargo build --release --locked
python3 -m experiments.range_checks --compiler target/release/xumi
target/release/xumi experiments/round3/scaling/Strip.xum --emit ir -o target/strip.json
python3 -m xumi_tools.ranges target/strip.json rounded --signed --unsigned phase_q \
  --assume phase_q=0:9 --bits 9 --round-even n:2
```

不变更 Rust 编译器、语法、库或历史实验。枚举只针对所选表达式与调用者允许的输入和寄存器旧值。没有完整状态可达性、四态、物理时序或通用数值推断的结论。
