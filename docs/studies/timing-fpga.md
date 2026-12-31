# FPGA 时序约束如何在工具中真正生效

**先看一条容易误判的路径。** 两个时钟异步，FIFO 的格雷指针跨域。工程里同时写了异步时钟组、最大数据延迟和总线偏斜。Vivado 可以忽略最大延迟并保留偏斜检查，常看的时序汇总又没有偏斜结果。Quartus Pro 的另一套命令却允许三者并存。即便两边都报告建立时间有余量，也很难据此回答“这组指针的每一位都查过了吗”。

以下按所链接的 AMD Vivado 和 Intel／Altera Quartus Prime Pro 版本查阅手册、示例与工程师记录。本地仅复查 Xumi 生成的 RTL，未在这两套工具上运行实现。下文对 Xumi 的建议均待验证。

## 同一条跨域通道的两种约束

| 检查 | Vivado XDC | Quartus Pro SDC |
| --- | --- | --- |
| 异步时钟间的数据路径 | 时钟组优先于假路径、最大或最小延迟、多周期。要保留 `set_max_delay -datapath_only`，应避开覆盖这条路径的异步组和假路径，其他确需豁免的路径单独处理。[UG903 优先级](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/Exceptions-Priority)与[异步信号](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/Constraining-Asynchronous-Signals) | `set_data_delay` 约束整条数据路径，异步组保留它，互斥组覆盖它。假路径在 21.2 及更早版本会覆盖它，自 21.3 起不再覆盖。普通 `set_max_delay` 仍受时钟组约束。[26.3 例外优先级](https://docs.altera.com/r/docs/683243/26.3/quartus-prime-pro-edition-user-guide-timing-analyzer/timing-exception-precedence?contentId=KCNsU9HNeelIvjDNWV0kww) |
| 各位到达时间之差 | `set_bus_skew` 独立于上述路径例外。AMD [格雷总线示例](https://docs.amd.com/r/2025.1-English/ug903-vivado-using-constraints/set_bus_skew-Example-Two)给出源周期 5 ns、目的周期 2.5 ns、偏斜上限 2.5 ns、数据路径上限 5 ns | `set_max_skew` 仍分析异步组，排除互斥组。要比较的路径须在同一条约束中，少于两条就没有结果。[25.3 最大偏斜](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/maximum-skew-set_max_skew) |

**约束值取决于协议和实现。** AMD 的[另一例](https://docs.amd.com/r/2022.2-English/ug903-vivado-using-constraints/set_bus_skew-Example-One)使用相同的两个时钟，控制信号经过四级同步器使能数据采样，给出的偏斜上限是 10 ns。Altera 的 [10G MAC 双钟 FIFO](https://docs.altera.com/r/docs/813663/26.1/low-latency-ethernet-10g-mac-ip-user-guide-agilextm-3-and-agilextm-5-fpgas-and-socs/dual-clock-fifo) 要求格雷指针偏斜在一个 312.5 MHz 周期内，用 `set_net_delay` 引导布局、用 `set_max_skew` 检查。按网限制延迟与限制整条路径的区别见 [Quartus CDC 示例](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/constraining-cdc-paths)。Xumi 应为每条通道记录约束依据、方向、允许的采样窗口与实际检查项目，避免给所有 CDC 套用同一个周期数。

## 让约束跟随设计，同时保留作用域

[verilog-axis #6](https://github.com/alexforencich/verilog-axis/issues/6) 中，使用者查过厂商 FIFO 和论坛后仍希望库附带可用模板。讨论中的脚本从写死一个实例名发展到逐实例寻找同步寄存器、从时钟引脚取周期。这里最值得借鉴的是随组件交付约束和可复查的时钟绑定。照抄特定版本综合产生的寄存器名，会把重命名的风险留给使用者。

- **随模块交付。** Quartus 的[实体级 SDC-on-RTL 示例](https://docs.altera.com/r/docs/683236/25.3/quartus-prime-pro-edition-user-guide/entity-based-sdc-on-rtl-constraints-example)指出，全局匹配 `*|meta0` 会误切别的 IP。独立的 `.rtlsdc` 可绑定模块并应用到各实例。Vivado [局部 XDC](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/XDC-Scoping-Mechanism) 里的 `get_ports` 可能返回顶层端口，也可能因中间插入缓冲而解析为层次引脚。Xumi 可让内联标注和独立文件都绑定声明，再核对每个实例最终解析到的对象类别。建议在两个无关模块中各放一个同名同步级，验证局部例外只命中预期实例。
- **每个派生钟明确来源。** Vivado 在主钟已定义时可为支持的 MMCM、PLL 等[自动派生](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/Automatically-Derived-Clocks)。同一对象上的手动时钟会抑制自动派生。手动定义时 [`-source`](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/User-Defined-Generated-Clocks) 接受端口或引脚。Quartus Pro [26.1 命令参考](https://docs.altera.com/r/docs/683432/26.1/quartus-prime-pro-edition-user-guide/derive_pll_clocks-quartus-sdc_ext) 将 `derive_pll_clocks` 支持限于 Arria 10、Cyclone 10 GX。Stratix 10 及之后系列的 PLL IP 自带相应 SDC。Xumi 原语包应声明器件、IP 附带文件、生成主体与预期波形。改倍频参数后检查实际主从关系和周期，避免再额外生成一份旧约束。

## 两个语法上合法的错误

**输出保持时间符号写反。** [工程师的推导](https://blog.abbey1.org.uk/index.php/technology/explaining-minimum-output-delays)记录了为何照着模板仍容易困惑。[UG949 公式](https://docs.amd.com/r/2024.1-English/ug949-vivado-design-methodology/Defining-Output-Delays)中，若共用系统时钟且两条时钟板延迟相等、固定，数据走线 0.2 至 0.6 ns，外部接收器建立 1.0 ns、保持 0.5 ns，则输出最大值为 1.6 ns，最小值为 **−0.3 ns**。把最小值截为零会放松保持要求。建议 Xumi 展示参考边沿、板延迟、接收器规格和换算结果，接受有符号的时间量。对 DDR，逐项核对每个参考沿的最小及最大值。Vivado 的[输入例五](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/Use-of-set_input_delay-Command-Options)和[输出例三](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/Use-of-set_output_delay-Command-Options)用 `-clock_fall -add_delay` 追加下降沿。

**多周期只看建立时间。** 改 setup 会联动 hold。Vivado [UG903](https://docs.amd.com/r/2026.1-English/ug903-vivado-using-constraints/set_multicycle_path-Syntax) 的 setup 默认相对目的钟，hold 默认相对源钟。Quartus Pro [26.1 命令参考](https://docs.altera.com/r/docs/683432/26.1/quartus-prime-pro-edition-user-guide/set_multicycle_path-quartus-sdc)的默认值为 `-end`。两边默认 hold 乘数均为 0。若明确指定 hold 乘数为 1 却省略 `-start` 和 `-end`，源、目的周期分别为 10、5 ns 时，Vivado 按源钟移动 10 ns，Quartus 按目的钟移动 5 ns。后端应显式选择参考端，展示调整前后实际发射和采样沿。要求设计者说明数据稳定和使能条件，避免见到计数使能就放宽整组路径。

## 从现有样例检查到布局布线

在仓库根目录复查当前 RTL。

```sh
python3 -m experiments.syntax examples/blink/next.xum
python3 -m experiments.syntax examples/storage/async_fifo.xum -P D=4
python3 -m experiments.syntax examples/storage/async_fifo.xum -P D=8
```

1. [Blink](../../examples/blink/next.xum) 只在 `clk` 上升沿更新，`tick` 选择数据。预期板上默认输入为 50 MHz 时仅约束一个 20 ns 主钟。把 `tick` 自动标成派生钟或把整个计数器标为多周期均应被测试捕获。
2. [AsyncFifo](../../examples/storage/async_fifo.xum) 的 RTL 中，写指针 `w_gray` 到 `seen_w_meta` 是源上升沿到目的下降沿，读指针 `r_gray` 到 `seen_r_meta` 方向相反。实查两组各从 3 位增到 4 位。后续按逻辑角色对照映射结果，逐位核对首级覆盖和第二级域内时序。故意沿用旧位宽、只约束一个方向或让同步链第二级也被切掉，应分别报告遗漏。复位释放、启动握手和数据存储路径需另查。详见[现有验证边界](../storage.md)。
3. **建议验收。** 对实现后的同一网表追踪每条约束的源位置、预期对象、实际路径、覆盖或忽略原因、最差余量与分析角。Vivado 查 [TIMING-24](https://docs.amd.com/r/2025.1-English/ug906-vivado-design-analysis/TIMING-24-Overridden-Max-Delay-Datapath-Only)、[`report_exceptions -coverage`](https://docs.amd.com/r/2025.2-English/ug906-vivado-design-analysis/Reporting-the-Timing-Exceptions-Coverage) 及 [`-ignored`](https://docs.amd.com/r/2026.1-English/ug906-vivado-design-analysis/Reporting-the-Timing-Exceptions-Being-Ignored)，另跑 [`report_bus_skew`](https://docs.amd.com/r/2024.2-English/ug906-vivado-design-analysis/Verifying-Timing-Signoff)。Quartus 查 [`report_sdc -ignored`](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/report-sdc)、[`report_ucp`](https://docs.altera.com/r/docs/683432/26.1/quartus-prime-pro-edition-user-guide/report_ucp-quartus-sta)、例外和偏斜、数据或网络延迟专项报告。区分未命中、命中却无路径、被覆盖、未执行、违规及通过。即使命中数正确，也要比较逻辑对象身份和方向。
