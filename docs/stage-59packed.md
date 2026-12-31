# 59　移位寄存器写法在 DSP 打包后丢失高位

**两份固定构建的 Yosys 都会正常退出，生成的八份目标网表却都把结果接到常数零。** [这个反例](../experiments/stage59packed/Product.xum)把[独立寄存器](../examples/stage59/Product.xum)改写成一个 32 或 48 位的移位寄存器，每拍右侧移入 16 位新乘积，最高 16 位送到同步清零的输出级。输入级同步清零，中间寄存器保留在途数据。该实验直接读 Xumi 导出的字级 RTLIL，未使用扩展包。

| 相同四组输入 | 结果 |
| --- | --- |
| Xumi 解释执行、未经器件映射的 RTLIL | 各 4 组通过 |
| Yosys 0.52 和 YoWASP 0.72 的 ICE40_DSP 前一刻 | 各 4 组通过 |
| 两版 ICE40_DSP 执行后立即检查 | 各 4 组出现 16 位无驱动 |
| 两版完整 `synth_ice40 -device u -top Product -dsp` | 各 4 组通过终态 `check -assert`，均丢失所有单元，逐拍验证失败 |
| 0.52 在综合前只给 `product` 加 keep | 4 组通过，保留 1 个 SB_MAC16、32 个 SB_DFFSR 与 32 或 48 个 SB_DFF |

[独立预期](../experiments/stage59dsp/replay.py)覆盖补码和无符号、两级和三级，逐组遍历 65,536 对 8 位输入，另含中途复位和沿间脉冲。每组 65,567 拍，196,702 次有效观察。两个版本均在第 9 拍（两级）或第 10 拍（三级）上升沿后首次出错。首个应见乘积为无符号 `1ee1` 或补码 `ffe1`，实测 `0000`。保留首差后，用同一个仿真程序和相同激励复核所有采样均为零，与独立预期对比每份错 195,122 次。[归档](../experiments/stage59packed/results.json)分开记录正例和错误网表。

## 从哪个步骤开始错

[实验](../experiments/stage59packed/__main__.py)用 Yosys 的 `-P` 在 ICE40_DSP 入口与下一步 ALUMACC 入口保存同一轮综合的 RTLIL，并检查日志中的步骤名。打包前完整宽度的 `$dff` 驱动 history，Icarus 用 iCE40 模型回放通过。打包后该寄存器消失，SB_MAC16 输出只驱动 history 的低 16 位。此时运行 `check -assert Product` 精确报出输出级所读的 `history[31:16]` 或 `history[47:32]` 无驱动。后续优化使终态检查失去这个线索。

[另一写法的崩溃](stage-59compat.md)在所测新版中消失，这个反例仍然失败。不能仅看工具版本、退出码和终态结构检查。交付前应核对实际映射和逐拍行为，保留两种等价描述。这里的 keep 依赖工程内部名称，只作定位对照。未检查其布局布线、时序或其他版本，也未据此推断所有移位寄存器都会失效。

## 复测

完整实验使用[两版固定工具](stage-59compat.md#复测)与同一份器件仿真模型。前一条命令可离线运行。后两条假定已按该页准备 `$work/alt` 和 Xumi release，输出目录须为新路径。`--compare` 允许编译器本体摘要变化，检查 RTLIL 与其余归档字段。命令成功表示复现预期故障，八份错误网表仍判失败。

```sh
python3 -m unittest discover -s experiments/stage59packed -t .
export XUMI_ICE_ROOT=${XUMI_ICE_ROOT:-/usr}
python3 -m experiments.stage59packed --compiler target/release/xumi \
  --updated "$work/alt/bin/yowasp-yosys" --out "$work/packed" --compare
```
