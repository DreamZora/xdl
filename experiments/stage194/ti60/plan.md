# Ti60F225C4：先核对真脚位和停钟时的行为

2027-01-01 · 预登记基线 `886fe7ae` · [第 194、197 阶段](../../../docs/roadmap.md#从算法改进到厂家对照)公开对照，不算新保留题。

## 先隔离选错封装、选错信号和选错约束

按[上游风险](../../../docs/studies/pir-regressions.md)分别查料号、引脚和真值。上游 [LiteX-Boards #932](https://github.com/litex-hub/litex-boards/pull/932) 涉及补齐差分时钟，[板级文件 a32bc4da](https://github.com/litex-hub/litex-boards/blob/a32bc4da10e4eaf23ca2434d95d466533dfa0131/litex_boards/platforms/efinix_ti60_f225_dev_kit.py)指向 C3。这里不用该平台生成配置；沿用[原反例](../targets/plan.md#titanium板级连线不能提供器件时序)，新增[官方 Pinout v1.1](https://www.efinixinc.com/docs/ti60_pinout-v1.1.xlsx)逐球核对。F225 应恰有 225 个不重复球位（A…R 跳过 I、O、Q，各 1…15）。B7/A7 确为同对 GPIOT_P/N_06，缺负腿要报错；本题不使用 HyperRAM。

[Efinix 套件指南 v2.4](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.4.pdf#page=7)与 [v2.6](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=7)均注明速度级可能变化。固定目标 Ti60F225C4，不由板名推定。按 [v2.6 表 1](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=10)与[表 12～13](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=18)对照 F225 表，期望如下：

| 对象 | 封装球 / bank / 时钟区 | 板级角色 |
| --- | --- | --- |
| GPIOL_P_18_PLLIN0 | B2 / 1B / L7 | 25 MHz 晶振 → 左上 PLL 的 REFCLK0；不能换接 P2 的 33.3333 MHz |
| GPIOR_P_06_CDI20 | K13 / 3B / R2 | SW5，低有效、内上拉。只在配置结束、CDI20 已释放的运行模式使用 |
| GPIOR_P_07 | K14 / 3B / R3 | D16 蓝灯，高亮 |
| GPIOR_N_07 | J14 / 3B / R3 | 换脚为 D17 蓝灯，高亮；撤回恢复 K14 |

换成 C3、换 F256 的 K14（同一球名反而是 GPIOR_P_06_CDI20）、抢占 CDI20、低亮、去上拉、重复占脚、用错参考、偷换灯号均须拒绝。两个 LED 方案应只改灯的去向，撤回一一相同。[v2.6 表 8](https://www.efinixinc.com/docs/ti60f225-devkit-ug-v2.6.pdf#page=15)中的 J9 允许三种电压；本次固定 5–6 对应 1.2 V，错填 1.8 V 不接受。不对实板跳线状态作推断。

## 先区分锁定、电气条件和时钟频率

[Ti60 v3.7 表 24、27、62](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=47)：仅对稳定参考释放低有效的 RSTN，复位低脉宽至少 10 ns。LOCKED 不同步，不能用普通上升沿采样代替停钟断言。选 CLKOUT0 送核心，核心看 25 MHz 上升沿；[约束指南 v5.0 第 12 页](https://www.efinixinc.com/docs/efinity-timing-closure-v5.0.pdf#page=12)警告无目标的 `create_clock` 会约束到虚拟钟。检查 SDC 的目标必须是实际核心时钟，不能只比较周期数字。

无需假定实际分频寄存器，先检验[第 189 阶段公式](../../stage189/README.md#追加判据后分频和输出计数器反馈)的 25 MHz 特例。N=M=1、O=2、反馈和输出共用 C=64，VCO 为 3.2 GHz，后分频 1.6 GHz，输出 25 MHz。单改 O=1，输出仍然相同但 VCO 仅 1.6 GHz，必须检出。两个数列都是频率试算，不是可编程取值或厂家选项。

## 逐沿预期，先错后对

- 直接复用[同一份分频核](../eg4/yadan_blink.xum)，只以工程参数将 24 MHz 改为 25 MHz，2 Hz、50% 占空比。每工作半周期 6,250,000 拍，计数器 23 位。低有效异步断言，撤销后两个上升沿保持复位，第三沿为工作拍 1。板级接线将 SW5 接到 PLL 的 RSTN；SW5 与 LOCKED 同时为高才撤销核心复位。失锁不应锁死 PLL 的复位请求。
- Xumi 核从复位开始，观察工作拍 6,249,999 / 6,250,000 为灭 / 亮；停高时立即复位，再跑至工作拍 12,499,999 / 12,500,000 为亮 / 灭。按每拍两个 tick（tick 0 低），两次释放各四 tick，初始复位两 tick，停高断言一 tick，共 37,500,011 tick，检查 18,750,007 次。提前一拍应在 tick 12,500,003 首错；灯反相应在 tick 0 首错。24 MHz 旧参数配 25 MHz 时序必须报 `E_TIMING_CONFLICT`。恢复使用未修改的源码重跑。
- 外部 RTL 台架独立驱动 SW5、LOCKED 和核心钟，不使用内部状态或仿真加速参数。撤销按钮但仍失锁，至少一段时钟不能算入工作拍；灯亮后停钟丢锁，仍应立即灭。重锁后验证完整周期，再在亮灯停钟时单独按下 SW5。分别断开锁定和按键对核心复位的作用时须报错，恢复同一份 RTL 后通过。
- 校验只用开发版 Xumi 与公开数据。[厂家验收](../../../docs/studies/fabric-benchmark.md#怎样才叫快过厂家)仍需 Efinity 合法同机环境、真实工程、外设映射、正确覆盖的时序、原生位流和独立回读。无实际器件包不得接受仅含板级接线的目录。

## 追加判据：分频器输入同时给原生物理时钟复核

以 `a905e18d` 为起点。[外部频率公式](#先区分锁定电气条件和时钟频率)只提供独立预期。用同一个 25 MHz 参考和相同的 O、C 值，交给 Xumi 的 `implement` 真实求解、检查与交付。复用 [189 的单寄存器样例](../../stage189/sample/device.toml)、引脚、时序角与[反馈关系](../../stage189/post-divider.toml)；保持 `part=sample`，不将测试表称为 C4。只改时钟、后分频和失锁合同。

- 按 [Ti60 v3.8 表 24](https://www.efinixinc.com/docs/titanium60-ds-v3.8.pdf#page=47)设 RSTN 最低持续时间 10,000 ps。0 ps 开始复位，10,000 ps 对稳定输入释放，等待时不能假报锁定。随后给定锁定、检测丢失、仅恢复参考、重新取得锁定。锁定与可用标志均应为 `0 0 1 0 0 1`。时刻只用于排序与复位脉宽测试，不假定真实锁定时间或保证参考中断总会被检测。
- 同一约束下原样显式交付、源表替换为编制包后交付，均应恢复 `0f`（上升、下降、两次上升观察 1、1、0、1），两角 12 项原检查仍存在。时钟参考和鉴相都是 25 MHz，反馈 64，VCO 3.2 GHz，后分频 1.6 GHz，输出回到 25 MHz。
- 缩短至 9,999 ps、释放时参考不在、丢失时误用保留锁定、复位中报告锁定、单改 O 到 1，逐项拒绝且不得产生交付目录。恢复后镜像及两角场景不变。错误位置按事件时间或 VCO 频率定位。
