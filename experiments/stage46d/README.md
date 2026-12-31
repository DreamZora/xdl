# 46d · 组合算术与移位试用库

## 事前约定

普通 Xumi 通过 `import std.math as M` 使用，输入均为已知位，补码用 `uint` 承载。无状态、时钟、额外拍或副作用。固定操作数宽度 W，W 至少为 1。与现有 `std.numeric` 的位宽转换、舍入和窄化分开，保持显式可组合。

- 加法同时给出低 W 位、无符号进位、补码溢出和两种饱和结果。减法对应借位，借入 1 多减一，借出 1 表示无符号结果为负。保留进位与溢出不同的正反例。
- 补码比较给出严格小于、最小值和最大值。幅值保留完整 W 位无符号表示，最负数不能被当作正数上限。
- 固定正移位量 1 到 W，动态移位量宽 `bits(W)`，动态版本显式限定 1 到 64 位。逻辑左移，右移可选零填充或符号扩展。移动量大于等于 W 时只剩填充值，不隐式截掉高位。固定零移位直接连线。
- 对小宽度穷举，另查非二次幂、符号边界、最高位、借位传递、超宽移位、非法参数、未绑定导入和可编译行为故障。独立整数模型给出期望，解释器和可用 ORC 各自核对。四种输出各用 Icarus 做综合前后回放，按同一 Yosys 流程列出触发器和组合代价。
- 保留 [RV32 ALU](../../examples/rv32/Alu32.xum) 和 [两级四点 FFT](../../examples/fft/Fft4.xum) 的原版，分别换入算术与移位、蝶形加减。操作码、移位掩码、定点缩放和舍入由工程决定。比较同一独立预期、实际状态与硬件代价。保留变差的情形，不修改默认后端。

## 从仓库根复测

[接口与代价](../../docs/stage-46d.md)列出位宽、饱和规则和三组配对。下面的单例用 8 位补码计算 127 + 1 和 127 − 1。仅加法发生有符号溢出。

```sh
echo '{"inputs":{"a":127,"b":1},"expect":{"sum_s":127,"difference_s":126,"add_overflow":1,"sub_overflow":0}}' | target/release/xumi \
  experiments/stage46d/Saturate.xum --library std.math=stdlib/std/math.xum --sim -
```

完整测量使用已有的默认程序和另建的 LLVM 21 ORC 程序。按[引擎说明](../../docs/stage-7d3.md)准备实际路径。单测只读归档，`--quick` 跳过硬件。完整复测需要 Python 3.10+、Yosys 0.52 和 Icarus 12.0。工作副本在临时目录。

```sh
python3 -m unittest discover -s experiments/stage46d -t .
python3 -m experiments.stage46d --compiler target/release/xumi --quick --compare
python3 -m experiments.stage46d --compiler target/release/xumi \
  --orc target/p45a/release/xumi --jobs 4 --compare
```

去掉 `--orc` 只执行默认引擎，未执行的路径不参与对照。`--compare` 忽略编译器二进制摘要，核对实际执行的样本、诊断、源库与导出摘要、故障首差、综合代价。另存结果使用 `--json target/math.json`。每份结果以独立整数模型为准。9 组故障只检查首差及此前轨迹，不能计为跑完原始输入。
