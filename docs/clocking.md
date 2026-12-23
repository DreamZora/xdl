# XDL 时钟与复位设计

`next` 只写下一状态。触发事件放在外层，寄存器在同一个有效沿读取旧值，再一起提交。把一个写入点的触发条件写在一个地方，避免每条方程各自选时钟。以下是原型的验收契约。

| 要描述的硬件 | 写法 | 观察时刻 |
| --- | --- | --- |
| 上升沿触发 | `sync rising(clk)` | 0 → 1 |
| 下降沿触发 | `sync falling(clk)` | 1 → 0 |
| 单个状态双沿更新 | `sync both(clk)` | 两种边沿都更新同一个状态。先提供行为仿真，无目标映射时拒绝通用综合 |
| 在高或低电平期间透明 | `latch high(gate)` 或 `latch low(gate)` | 打开期间输入变化就传到输出，关闭后保持 |
| 带使能的触发器 | `next q = enable ? d : q` | 仅在所属域的有效沿采样，复位优先 |

两个独立的上升沿与下降沿寄存器保留两份状态。把它们写入同一个寄存器会产生多驱动。使用专用 DDR 端口时还要定义输出对齐和延迟，参考 [AMD IDDR 模式](https://docs.amd.com/r/en-US/am010-versal-selectio/IDDR-Modes)。透明锁存的电平行为可参考 [AMD LDCE](https://docs.amd.com/r/2026.1-English/ug953-vivado-7series-libraries/LDCE)。本实验只定义干净的 0/1 时钟，不用 RTL 的 X/Z 边沿规则推导真实硬件行为。

## 时钟域的边界

- 单时钟简写保留。具名域绑定时钟输入、采样边沿、复位来源、极性和释放方式。参数与常量不属于任何时钟域。普通信号不能作时钟，时钟不能当数据使用。多域数据端口必须标明所属域，不能按首次使用猜测。参考 [Veryl 域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)。
- 频率相同、名称相近、共用复位信号均不能证明两个域同步。多个边沿在相同仿真时刻触发时，先取样所有旧值，再同时提交。将来引入原生仿真时应以事件时间和有效沿调度，不能按源码顺序逐块更新。
- Blink 的分频脉冲通常用作使能。暂停计数不应阻止复位，参考 [SpinalHDL 的时钟使能优先级说明](https://spinalhdl.github.io/SpinalDoc-RTD/master/SpinalHDL/Structuring/clock_domain.html)。真实的派生时钟、门控、时钟切换需另行定义来源、相位、周期、占空比、目标原语及约束。普通布尔逻辑没有这些信息。
- 同步复位在有效沿采样。外部异步复位需要按目的域分别处理释放，停钟仍可断言，停钟时不应提前释放。参考 [AMD 复位同步器](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_ASYNC_RST)。
- 两级同步器只用于能保持足够久的独立单位电平。短脉冲需要事件协议，相关多位数据需要握手或异步 FIFO。参考 [AMD 单位同步器](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_SINGLE)及[独立位数组的限制](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_ARRAY_SINGLE)。

## 需要通过的反例

1. 非活动沿及两个沿之间改变数据，边沿寄存器保持，打开的锁存器跟随。禁能与复位同时出现，复位获胜。
2. 同钟正负沿写入同一寄存器、跨域条件和别名、未标域的多钟端口、复位被当作数据均要定位到源码。
3. 目的时钟停止时断言、解除复位。恢复时钟后检查同步释放和数据延迟，源和目的同时采样时读取旧值。
4. 常规 RTL 仿真和逻辑综合只能检查数字行为和结构。亚稳态、恢复与移除时间、时钟偏斜、脉宽、物理布局和时序收敛需由目标工具另验。
