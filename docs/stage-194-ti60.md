# Ti60F225C4：25 MHz → 2 Hz，先核对封装与丢锁复位

[工程与启动命令](../experiments/stage194/ti60/README.md) · [判据](../experiments/stage194/ti60/plan.md) · [迁移边界](stage-194-targets.md#titanium-ti60f225c4)

**不要从开发板名字推定速度级或直接照抄 C3 工程。** [套件指南 v2.4](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.4.pdf#page=7)和 [v2.6](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=7)都提到速度级会变。独立比较选 Ti60F225C4，公开 [Pinout v1.1](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx) 提供封装事实，不提供这个速度级的时序模型。

## 按真实分频比检查 Xumi 源码与合并 RTL

[Actions 53207302180](https://github.com/DreamZora/xumi/actions/runs/53207302180/job/164767853850) · [受测修订 a905e18d](../experiments/stage194/ti60/evidence/53207302180/report.json) · Xumi 0.1.0-alpha.1 release，Rust 1.99.0，Icarus Verilog 12.0，Ubuntu 26.04。[预登记](../experiments/stage194/ti60/plan.md)的分频和复位检查通过。没有厂商实现、器件位流、STA 或上板结果。

- **封装。** [独立核对](../experiments/stage194/ti60/ballmap.py)了 F225 和 F256 的全部 225、256 个球位坐标，并把所用脚的信号、bank、时钟区和复用角色逐一对应。只改板级灯绑定 K14 → J14 → K14，B2 与 K13 保持。11 个错误全部检出，包括只把 F256 表的 K14 搬入 F225：这个球在 F256 是按键信号所在的 CDI20，并非蓝灯输出。没有将其余未用球的功能逐项与原理图比对。
- **Xumi。** 同一份 [YADAN 源码](../experiments/stage194/eg4/yadan_blink.xum)改参数即可在 25 MHz 工作。复位控制器四组输入全验，分频核 37,500,011 tick、18,750,007 次灯检查。每 6,250,000 个工作拍翻转一次。反相在 tick 0 报错，提前一拍在 tick 12,500,003 报错；参数未改仍是 24 MHz 时，在约束第 3 行报告冲突。单独的板级目录不能当作原生器件包。
- **合并 RTL。** 从 [Verilog](../experiments/stage194/ti60/evidence/53207302180/divider.v)和[源码映射](../experiments/stage194/ti60/evidence/53207302180/divider.v.map.json)可见 23 位计数、1 位灯状态和 2 位释放链。[复位控制](../experiments/stage194/ti60/evidence/53207302180/startup.v)在失锁时保留 PLL 启动请求，让分频核异步复位。[外部台架](../experiments/stage194/ti60/tb.sv)先给 5 个未锁定时钟，去除锁定条件后灯在报告锁定后的第 6,249,997 沿提前亮；去除按键对核心的作用后，最后一次停高按键未能熄灯。恢复原稿后共通过 6,250,000 + 18,750,000 个工作沿；两次停高分别用 2 ns 的低 LOCKED 和单独按键复位。

这里给定了锁定状态，没有从模拟模型预测何时锁定。2 ns 是数字故障输入，不是硅上可捕获最小脉宽。约束中只有主钟，不能用 Verilog 上的同步器标记证明工具保留了释放链，仍需核对综合后两个实际触发器、连接、复位极性以及恢复和移除时序。

## 同样输出 25 MHz，为什么要拒绝其中一种？

[Actions 53208555666](https://github.com/DreamZora/xumi/actions/runs/53208555666/job/164771825189) 在 `936e8cec` 完整复验上面两条路径，另按[追加判据](../experiments/stage194/ti60/plan.md#追加判据分频器输入同时给原生物理时钟复核)对照[实际调用结果](../experiments/stage194/ti60/evidence/53208555666/report.json#L195-L276)。用第 189 阶段的独立[单寄存器样例](../experiments/stage194/ti60/evidence/53208555666/sample/)检验物理时钟检查器，不用分频核的逻辑替代 PLL。

给定 25 MHz 参考、鉴相输入不分频、反馈取输出计数器 64、后分频 2。Xumi 算出 VCO 3.2 GHz、后分频输出 1.6 GHz、最后输出 25 MHz。只把后分频改成 1，VCO 降到 1.6 GHz，低于[表 62](https://www.efinixinc.com/docs/titanium60-ds-v3.8.pdf#page=74)的 2.2 GHz 下限；即使后两级输出频率不变，原生实现也拒绝交付。

复位维持 10,000 ps 时，复位、释放、锁定、检测丢失、恢复参考、重新锁定的有效位依次为 `0 0 1 0 0 1`。缩短 1 ps、释放时参考未恢复、复位中报告锁定、错误保留锁定分别定位到 9,999、10,000、0 和 13,000,000 ps。五种错误都没有留下交付目录。撤回错误并改用编制包后恢复单字节 `0f` 与两角 12 项检查。这个字节只配置样例的三条连线和一个寄存器，不能下载到 Ti60。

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
