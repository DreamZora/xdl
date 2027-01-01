# Ti60F225C4：25 MHz → 2 Hz，先核对封装与丢锁复位

[工程与启动命令](../experiments/stage194/ti60/README.md) · [判据](../experiments/stage194/ti60/plan.md) · [迁移边界](stage-194-targets.md#titanium-ti60f225c4)

**不要从开发板名字推定速度级或直接照抄 C3 工程。** [套件指南 v2.4](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.4.pdf#page=7)和 [v2.6](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=7)都提到速度级会变。独立比较选 Ti60F225C4，公开 [Pinout v1.1](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx) 提供封装事实，不提供这个速度级的时序模型。

## 原理图交叉检查

[官方原理图 v1.4 第 9 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=9)显示 K14 和 J14 分别通过 Q2、Q3 驱动两颗蓝灯，K13 的 SW5 按下接地，另有 R63 上拉至 VCCIO3B。检查里删去的是套件指南要求的**内部**上拉，不能据此推断原板输入会悬空。[第 10 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=10)的 X2 通过 R86 将 25 MHz 送往 GPIOL_P_18_PLLIN0，[第 12 页](https://www.efinixinc.com/docs/ti60f225-dev-board-schematics-v1.4.pdf#page=12)可追到 B2。板上另有 33.3333 MHz 的 X3，换接到其 P2 不能继续用 40 ns 约束。

## Efinity 对照输入

以下仅用于获得授权后的厂商工程。把两份 Xumi 导出的 Verilog、[顶层接线](../experiments/stage194/ti60/ti60.v)和[主钟 SDC](../experiments/stage194/ti60/ti60.sdc)放入独立、全 ASCII 路径。按 Efinity Project Editor 建立 `ti60.xml`，顶层 `ti60`，综合源为 `ti60.v`、`divider.v`、`startup.v`。在 Interface Designer 以[板级表](../experiments/stage194/ti60/board.toml)的条件连接：

| 核心端口 | 接线与角色 |
| --- | --- |
| `clk` | [25 MHz 振荡器](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=10)在 B2，BANK1B，1.8 V，GPIOL_P_18_PLLIN0。接左上 PLL 的 REFCLK0；选择 25 MHz 的 CLKOUT0 送全局网络，按[表 24、27](https://www.efinixinc.com/docs/titanium60-ds-v3.8.pdf#page=47)核对输出反相、相位和实际采样沿。板表写 PLL_TL0，器件表写 PLL_TL，以封装、位置和源脚核实 |
| `pll_locked`、`pll_rst_n` | 前者输入自 PLL 的异步 LOCKED，后者输出到 PLL 的 RSTN。按键按下保持复位至少 10 ns，且仅在参考稳定后松开。这是本题的前置条件，电路没有测量参考的稳定度 |
| `button_n` | [SW5](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=18) 在 K13，GPIOR_P_06_CDI20；用户模式、内部上拉、非寄存输入。配置阶段另有 [CDI20 用途](https://www.efinixinc.com/docs/titanium60-ds-v3.8.pdf#page=83) |
| `led` | D16 蓝灯在 K14，GPIOR_P_07，高有效非寄存输出；换脚比较改成 D17 蓝灯 J14，GPIOR_N_07。只允许其中一个出口。与按键同属 BANK3B，本次假定 [J9 5–6](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=15) 的 1.2 V 条件 |

按命令行手册 [v1.0](https://www.efinixinc.com/docs/efinity-command-line-v1.0.pdf#page=6) 与 [v1.1](https://www.efinixinc.com/docs/efinity-command-line-v1.1.pdf#page=6) 的表 3，在获准环境加载 `bin/setup.sh` 后，先在工程目录运行 `efx_run.py ti60.xml --flow interface`。对照 [Interface Designer 的约束与时序报告](https://www.efinixinc.com/docs/efinity-timing-closure-v5.0.pdf#page=12)，检查 `outflow/ti60.pt.sdc` 与 `ti60.pt_timing.rpt` 是否对应核心 `clk`，周期 40 ns；以实际时钟波形及偏斜约束为准，同一时钟不应重复创建。不能把 LED 和异步释放链缺失的外部延时填零。必要时先补工程约束再执行：

```sh
efx_run.py ti60.xml --flow compile
```

`compile` 包含综合、布局布线和位流，`full` 还包含仿真。两者不可混计。另开相同输入的工作目录测 `map` 和 `pnr` 时不拿两次总耗时相减作为编码时间。按[厂家同条件判据](studies/fabric-benchmark.md#怎样才叫快过厂家)核对实际端点、复位同步链、时序与镜像后再谈速度。这里没有可复用的 Efinity 工程 XML、PLL 配置位、整片 XLR 模型或独立读回器。
