# 厂商原语的接口、时序和验证陷阱

调研范围包括 AMD 的器件原语与参数化宏、Intel/Altera 的生成式 IP、Lattice 的 I/O 单元。以下依据指定版本的手册、实例模板与工程记录，未在本机运行厂商工具或上板。文中的 Xumi 检查和试验均为提案。

## DDR 输入要说清哪两个样本在何时组成一对

设单根数据线在第 k 个上升沿采得 Rₖ，紧接的下降沿采得 Fₖ。使能恒开，复位已释放。根据 [7 系列 IDDR 的模式与例化模板（UG953 2023.2）](https://docs.amd.com/r/2023.2-English/ug953-vivado-7series-libraries/IDDR)，流水线填满后可推得下表。观察点取沿后输出稳定时刻。

| `DDR_CLK_EDGE` | 上升沿 k 后的 (Q1, Q2) | 下降沿 k 后的 (Q1, Q2) |
| --- | --- | --- |
| `OPPOSITE_EDGE` | (Rₖ, Fₖ₋₁) | (Rₖ, Fₖ) |
| `SAME_EDGE` | (Rₖ, Fₖ₋₁) | (Rₖ, Fₖ₋₁) |
| `SAME_EDGE_PIPELINED` | (Rₖ₋₁, Fₖ₋₁) | (Rₖ₋₁, Fₖ₋₁) |

若协议要求一组数据从上升沿开始且整组在下一上升沿交付，第三行满足要求。第二行也在上升沿交付，却把前一组的尾部和本组的头部放在一起。只看上升沿还会漏掉前两行的差异。

- **换代会改变接线。** 7 系列 `IDDR` 有 `CE`，`SRTYPE` 选择同步或异步，`S` 和 `R` 至少一个须接地。[UltraScale IDDRE1（UG974 2025.1）](https://docs.amd.com/r/2025.1-English/ug974-vivado-ultrascale-libraries/IDDRE1) 需要考虑 `C` 与 `CB` 的有效极性，只有高有效异步复位 `R`，无 `CE`。Vivado 会把它实现为 `ISERDESE3`。核对综合网表时需保留这种转换关系，不能只搜源例化名。
- **换厂商会改变样本顺序。** Intel [ALTDDIO_IN 17.0 的端口表](https://docs.altera.com/r/2iMYEok6oy8PDTcVZveljQ/TDMGcho9HxS184oiPg1IYQ?contentId=4HP6dZYFudzqHWzuBB3XSw)规定 `dataout_h` 对应上升沿、`dataout_l` 对应下降沿。[IOE 输入示例](https://docs.altera.com/r/docs/683148/current/input-configuration?contentId=3cbbRBMUNcko3mxnXxZuOQ)先取下降沿样本，再取上升沿样本，并将前者对齐至上升沿。若接口按时间先后排序，这个例子中先交付的是 `l`。该结论限于所示配置。
- **双向引脚是物理资源。** [Lattice iCE40 技术库 3.3，第 82–83 页](https://www.latticesemi.com/api/document/download?id=52206#page=82)中，`SB_IO.PIN_TYPE` 的低两位选输入功能，高四位选输出功能。寄存输入与 DDR 输入都可用低两位 `00`，DDR 还需接出 `D_IN_0` 和 `D_IN_1`。双向 DDR 示例取 `100000`，若要求输出使能也寄存，按表 4.2 高四位应改为 `1100`。手册还建议在 iCEcube2 中常使能时留空 `CLOCK_ENABLE`，显式接 1 会多用 LUT。这条省略规则须限定工具与端口。

**给 Xumi 的测试。** [双沿状态](../../examples/clocks/both.xum)只有一个输出，[正负沿各采一次](../../examples/clocks/phases.xum)有两个独立数据输入。两者都不能自动套用单引脚 IDDR。新增单引脚用例，输入按升、降、升、降依次给 0、1、1、0。第二个上升沿后检查三个模式分别为 (1,1)、(1,1)、(0,1)，随后下降沿后分别为 (1,0)、(1,1)、(0,1)。另测首对有效时间与暂停。需要独立使能却选了无对应端口的实现时，拒绝直接绑定并指出缺失的行为。

## RAM 的掩码、冲突和延迟要一起匹配

[AMD XPM_MEMORY_SDPRAM，UG974 2025.1](https://docs.amd.com/r/2025.1-English/ug974-vivado-ultrascale-libraries/XPM_MEMORY_SDPRAM) 用 A 写、B 读。`WRITE_MODE_B` 控制读出行为，默认 `no_change`。`READ_LATENCY_B` 默认 2，块 RAM 至少 1，分布式 RAM 可取 0。`enb` 发起读，`regceb` 控制输出末级。按字节写时每个 `wea` 位控制 8 或 9 个数据位，整字写只需 1 位。

[仓库里的 Ram](../../examples/storage/ram.xum) 默认宽 8，按位掩码，要求一拍返回旧字。假设上一次读出 0x52，目标旧字 0xA5，本次同址写 0x3C，掩码 0x0F。正确读出是 0xA5，下次读是 0xAC。保持上次输出会错成 0x52，把非零掩码压成整字写会存成 0x3C。这个实例即使修正延迟和冲突参数，单个 8 位宏仍不能直接承接任意逐位掩码。可评估拆分存储或通用逻辑，要求指定资源时应报出不匹配原因。[现有 RAM 规则](../storage.md#ram-端口与冲突)还要求禁读保持、越界处理和复位保留数组。

[Altera Agilex 5 存储器手册 25.1.1，表 13–14](https://docs.altera.com/r/docs/813901/25.1.1/embedded-memory-user-guide-agilextm-5-fpgas-and-socs/mixed-port-read-during-write-mode)针对同钟不同端口的碰撞列出另一层差异。MLAB 的旧值模式要求寄存输出，IP 用额外软逻辑实现。若选不关心模式，手册给出用 `RDW_DONT_CARE_IS_X` 编译仿真库的例子。Xumi 应分别记录原生能力、额外逻辑、适用时钟关系及模型编译选项。要求确定旧值时不能接受不关心模式，即使某次仿真恰好读出旧值。

## 约束和模型也随实现变化

- [Quartus Prime Pro 25.3](https://docs.altera.com/r/docs/683243/25.3/quartus-prime-pro-edition-user-guide-timing-analyzer/derive-pll-clocks-derive_pll_clocks)将 `derive_pll_clocks` 限于 Arria 10 和 Cyclone 10 GX，其他受该版支持的器件由 IP 绑定的约束推导。该命令还可能处理收发器时钟和 LVDS 多周期约束。[LVDS SERDES IP 25.3.1 的 PLL 核心时钟示例](https://docs.altera.com/r/docs/683520/25.3.1/lvds-serdes-ip-user-guide-arria-10-and-cyclone-10-gx-devices/timing-analysis-when-using-pll-core-clocks?contentId=z82tk8AKbONrvFNVkLdkLw)要求项目先列 IOPLL 的 `.qip`，再列 SERDES 的 `.qip`。因此包应声明适用器件、工具版本与版本类别、约束前置依赖、谁创建时钟，以及预期的时钟和例外。改变 PLL 参数后重新核对实际报告。
- [Vivado UG900 2025.1 的 UNISIM 示例](https://docs.amd.com/r/2025.1-English/ug900-vivado-logic-simulation/UNISIM-Library?contentId=4PjJP0~gcgMuW1tsBELklg)要求 Verilog 原语名大小写精确匹配，可用 `-L unisims_ver` 指定功能仿真库。包需分别声明综合输入、功能模型、时序分析数据和各自的工具要求。缺少可执行模型时允许只导出声明支持的硬件路径，仿真需明确指出哪个实例无法运行。把库版本、文件摘要和宏定义计入模型缓存，避免沿用旧行为。

## 工程师实际遇到了什么

| 一手反馈与证据边界 | 建议加入的回归或诊断 |
| --- | --- |
| [LiteSPI #62](https://github.com/litex-hub/litespi/issues/62) 中，用户从 nextpnr 布局失败追到两个 `SB_IO` 串接。维护者复现并提出[每根 DQ 合成一个物理单元](https://github.com/enjoy-digital/litex/pull/2520)的方案，报告精简工程通过布局布线，仍待板测。 | 展开后检查封装脚所有权和允许的接线，若 `PACKAGE_PIN` 接到内部数据网，列出两个实例路径和对应源行。 |
| [Yosys #118](https://github.com/YosysHQ/yosys/issues/118) 中，用户怀疑 iCE40 DDR 输出相位接反。维护者追到 Verilog 事件队列里新旧值交替，修正模型后用户确认仿真毛刺消失。此例没有实板结论。 | 针对时钟转发分别检查每半拍的稳定值和边沿事件次数。只看最终电平可能漏掉一次误触发。 |
| [Philip Abbey 对 Vivado 2022.1 XPM 的实验](https://blog.abbey1.org.uk/index.php/technology/exploring-xilinx-xpm-memory)记录了反复核对参数组合的成本，开启碰撞报告还会带来大量与实际冲突无关的警告。 | 提供按用途选的参数组合，显示最终有效值和来源。将配置提示去重，实际冲突保留首个事件、地址及端口，保留原始日志供复查。 |
| [Quartus 用户 BKB](https://community.altera.com/discussions/quartus-prime/generated-visible-in-report-clocks-but-the-same-generated-clock-not-found-during/321162)在时钟列表看到了派生时钟，却发现所需的分组约束未生效。用户补上顶层参考钟后警告消失。这一例不能推出所有项目都应重复建钟。 | 按加载顺序列出约束来源、执行时匹配到的对象和最终生效范围。分别报告文件已读、时钟已建、目标例外已生效。 |
