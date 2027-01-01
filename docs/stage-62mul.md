# 62a　参数化的无复位乘积历史

**现有静态生成已经能按实际拍数分配中间状态。** 每个 `Stage` 有独立的 16 位寄存器和共同的时钟，特化定义只保留一份。若需要逐级命名和追踪，可用[子实例写法](../examples/stage62mul/Product.xum)。单个[移位寄存器](../experiments/stage59packed/Product.xum)也只占所需状态，代价是按位段定位历史。此例不足以单独提出新的语法。

## 三种写法

[事前判据与源例](../experiments/stage62mul/README.md) `fd14b7e2` 延续[逐级声明](../examples/stage59/Product.xum)的时序。上升沿 n 采入两个 8 位数，正常运行时在 n+STAGES+1 沿后交付 16 位全积。MODE=1、2 分别用无符号与补码。同一时钟的输入与输出级通过 `next` 同步清零，中间状态始终前进。单拍清零不能丢弃此前的在途乘积。[XDelay](../experiments/stdlib/std/XDelay.xum)有有效位、暂停及整体同步清空，在这里直接替换会改变行为。

| 写法 | 源码行 | 展开位数，两级 / 三级 | 可排查性 |
| --- | ---: | ---: | --- |
| 逐级声明 | 25 | 80 / 80 | 按 first、second、third 读状态，两级时第三组仍有更新，输出不读取它 |
| 移位 | 20 | 64 / 80 | 历史位于一个字中，需核对拼接顺序与切片边界 |
| 静态生成 | 23 + 8 | 64 / 80 | 由顶层 `delay[i]` 回到 [Stage.word](../examples/stage62mul/Stage.xum)，展开路径形如 `Product.delay$gen$1.word` |

源码行剔除空行和整行注释。首次试写 `sync rising(clk) reset none` 会得到 `E_SYNTAX`，用有名字的 `domain pipe = rising(clk) reset none` 加 `sync pipe` 即可表达。静态循环只建立子实例与输入接线，寄存器在子模块内部声明。以上只描述观察路径与代码规模，没有进行真人效率评审。

## 行为和通用综合

[程序](../experiments/stage62mul/__main__.py)与[归档](../experiments/stage62mul/results.json) `1d7b3c68` 对三种表示、两种符号、两个深度逐项核对。每组用[独立输入历史](../experiments/stage59dsp/replay.py)运行 65,567 拍，含 65,536 对操作数、沿间清零脉冲、中途清零和排空。解释器、Verilog、SystemVerilog、字级 RTLIL、门级 RTLIL 以及字级 RTLIL 的 Yosys 通用综合网表每路通过 196,702 个已知值观察点。解释器另查首次上升沿之前 16 位皆未知。

- 首沿仅清零一次，连续输入 2、5。六次上升沿后，两级依次观察到 0、未知、未知、0、10、10，三级为 0、未知、未知、未知、0、10。上述六条路径均复核，冷启动不外推到器件。
- 只在首级错误清零，两级、三级在事件 46、49 首次丢失有效乘积。提前读取一级，首差分别是事件 23、26。12 组各两次 Xumi 错误修改，均按独立预期检出事件和具体值。
- 通用综合后三种表示的寄存器和各门型数相同。两级保留 64 个触发器，三级 80 个，其中 32 位同步清零。无符号另有 354 个组合单元，补码 423 个。逐级声明中无人读取的 16 位被综合消除。生成版另有 2 或 3 个无连接的 `$scopeinfo` 层次标记，未计入电路单元。

## 生成层次的器件验收

[器件程序](../experiments/stage62mul/device.py)和[独立归档](../experiments/stage62mul/device.json) `b7f91579` 沿用 [59d](stage-59.md) 的显式外移任务、UP5K-SG48、种子 41、50 MHz 与补充组合时序的独立 nextpnr。每组实际映射及布线后各重放 196,702 个观察点。原样使用交付 JSON，只有 Verilog 实例计数剔除了已核对的层次标记。

首轮路径检查误报缺少组合延迟。网表中乘法单元名含 `delay$gen$0`，SDF 中写作 `delay\$gen\$0`。现在先按真实单元逐一核对转义名和每个互连的引脚，另存只解码美元号和方括号的分析副本，再检查每条弧。保留原始 SDF 及两份摘要。[反例](../experiments/stage62mul/test_device.py)包含重复、错误实例、非法转义形式和不存在的引脚。适用范围仅为此处实测的 SDF 格式。

| 符号 | 中间级 | 逻辑单元 | 同步数据建立路径 / 捕获端点 | 建立裕量 |
| --- | ---: | ---: | ---: | ---: |
| 无符号 | 2 | 66 | 236 / 48 | +4.194 ns |
| 无符号 | 3 | 82 | 252 / 64 | +2.766 ns |
| 补码 | 2 | 65 | 312 / 48 | +4.290 ns |
| 补码 | 3 | 81 | 328 / 64 | +4.299 ns |

每组一个旁路硬乘法器，资源与第 59 阶段另外两种写法相同，布局及裕量可不同。未验内部寄存器模式、保持、复位路径、外部时序、实板或工具的默认 DSP 打包。

## 复现

仓库根运行。使用默认 Xumi release、Icarus 12.0、Yosys 0.52 及 ABC。两项完整实验各运行两次，结果完全一致。器件实验另需[固定版依赖](../experiments/stage53db/README.md#复测)和原始 iCE40 数字模型。比对时只允许 Xumi 与独立 nextpnr 程序摘要变化。

```sh
python3 -m unittest discover -s experiments/stage62mul -t .
cargo build --release --locked --bin xumi
target/release/xumi examples/stage62mul/Product.xum --lib examples/stage62mul/Stage.xum \
  -P MODE=2 -P STAGES=3 --emit ir
work=$(mktemp -d)
python3 -m experiments.stage62mul --out "$work/logic" --compare
ice=.worktrees/upstream/icestorm-3e2956fe
python3 -m experiments.stage62mul.device --out "$work/device" --compare \
  --patched ".tools/nextpnr-up5k-0.9/bin/nextpnr-ice40" --icestorm "$ice"
```
