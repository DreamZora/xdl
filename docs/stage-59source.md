# 59　普通 Xumi 源码实现等拍外移

[Product.xum](../examples/stage59/Product.xum)（`858710e9`）把[前一项物理对照](stage-59dsp.md#等拍数的外部寄存器)的延迟直接写入工程源码。整个模块使用普通 Xumi，编译和解释无需器件包。每拍采样一对 8 位输入，`MODE=1` 用无符号全积，`MODE=2` 用补码全积。两种模式均输出 16 位。`STAGES=2` 时第 n 个上升沿的输入在第 n+3 沿后可见，`STAGES=3` 时为 n+4。两种都是另选的工程延迟，不能替换原来的一拍接口。

## 端点清零与在途乘积

`reset none` 允许中间寄存器每拍无条件前进。`rst` 是同步采样的数据输入，拉高时通过 `next` 显式清零 x、y、p，未冲刷中间级。单拍复位会压掉当拍结果，并在未来的积流里插入零。复位前已经进入流水线的其他结果仍会交付。静态 `if` 只选择组合表达式，当前不能在其内部声明寄存器。两级配置的第三组 16 位仍出现在源码和直接输出中，未接到可观察结果，器件综合将其消除。

单独的[冷启动试验](../experiments/stage59source/cold.v)维持输入 2 和 5，仅在首个上升沿复位。解释器和四份逻辑导出在后续上升沿观测到完全相同的已知位与未知位。

| STAGES | 从首个上升沿起，按序读取六次 |
| ---: | --- |
| 2 | 0、未知、未知、0、10、10 |
| 3 | 0、未知、未知、未知、0、10 |

只给一拍复位无法保证接下来每个结果都已知。使用方可以等待流水线填充，或另行设计有效位。这里没有对芯片上电状态作假设。主试验从五拍复位开始，不把逻辑冷启动结果外推到器件模型。

[完整复测](../experiments/stage59source/__main__.py)与[归档](../experiments/stage59source/results.json)（`d17db7ea`）复用独立[历史乘积与激励](../experiments/stage59dsp/replay.py)，每组覆盖 65,536 个输入对，共 65,567 个上升沿，含运行中连续一拍与两拍复位，以及只跨下降沿的短脉冲。无域复位的电路使用 `--events --known-bits`，隐式 `--sim` 当前拒绝此配置。解释器确认首次上升沿前未知，此后与 Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL、器件综合和布线后数字模型分别完成 196,702 个已知值检查。若错误地把 first 也同步清零，解释器在事件 46 或 49 捕获应交付非零结果却得到零的首差。另验 `STAGES=1`、`STAGES=4` 和 `MODE=3` 均触发参数约束。

## 从字级 RTLIL 直接映射

实测 Yosys 0.52 默认 `synth_ice40 -dsp` 在四种配置的 `ICE40_DSP` 步骤崩溃。仅标记乘积线 `keep` 虽可生成一个 DSP，但其附加参数与精确时序库不匹配。以下流程将 `synth_ice40` 在 `coarse` 前分段，调用 Yosys 随附的 `mul2dsp.v` 与 `ice40/dsp_map.v` 映射组合乘法，跳过可选的 `ice40_dsp` 寄存器合并，再完成普通综合。没有改写 Xumi 生成的网表或合成后的器件网表。每组恰好保留 32 个同步复位端点触发器、32 或 48 个无复位触发器和一个 16×16 旁路乘法器。

| MODE | STAGES | LC | 乘法路径 / 额外寄存器路径 | 捕获端点 | 最慢建立路径，ps | 50 MHz 裕量，ps |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 2 | 66 | 204 / 32 | 48 | 15,630 | +4,370 |
| 1 | 3 | 82 | 204 / 48 | 64 | 16,253 | +3,747 |
| 2 | 2 | 65 | 280 / 32 | 48 | 15,298 | +4,702 |
| 2 | 3 | 81 | 280 / 48 | 64 | 15,749 | +4,251 |

四份 UP5K-SG48 均重新布局布线，种子 41，自动管脚。用[逐脚检查](../experiments/stage59dsp/external.py)核对时钟、复位、各位顺序、1,128 条路径及 224 个端点，表中 DSP 弧按皮秒向上取整。结果限于上述映射和同钟数据建立检查。详见[内部时序缺口与手册边界](stage-59dsp.md#内部为什么仍不能确认频率)。未签核内部寄存器模式、保持、外部接口、复位路径、其他工作角或实板。

## 复测

从仓库根运行。实际重建沿用 [53db 环境](../experiments/stage53db/README.md#复测)，`XUMI_ICE_ROOT` 指向含 `share/yosys/ice40/cells_sim.v` 的前缀。两次完整运行一致。`--compare` 只允许更换 Xumi 与隔离布局布线器的程序摘要，其余归档逐项比对。

```sh
python3 -m unittest discover -s experiments/stage59source -t .
cargo build --release --locked --bin xumi
target/release/xumi examples/stage59/Product.xum -P MODE=2 -P STAGES=3 --emit sv
ice=.worktrees/upstream/icestorm-3e2956fe
work=$(mktemp -d)
python3 -m experiments.stage59source --compiler target/release/xumi \
    --icestorm "$ice" --patched ".tools/nextpnr-up5k-0.9/bin/nextpnr-ice40" \
    --out "$work/replay" --compare
```
