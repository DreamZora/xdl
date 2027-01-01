# 换器件描述能否换架构：三家 FPGA 的判别用例

2027-01-01 · Xumi `252ec078`。**先让同一份描述回答三个问题：哪些功能能同时装下，哪些信号能同时接通，哪些状态能在指定时刻观察到。** [现行合同](../../experiments/fabric/contract.md)有固定单元种类、单输出 LUT 和全局 LUT 输入数；[站点](../../src/fabric/mod.rs)共享资源号就互斥，[布线](../../experiments/fabric/routing.md)已能查导线争用和配置位冲突。还需表达跨站点和开关的条件共享，不能靠不断加单元名，也不能为没有配置位依据的限制编造一位。

下列硬件事实来自指定手册；判别用例是建议，未跑厂商工具。Altera 的 Arria 10 架构引用均为手册 683461 的 2026-04-28 版。要求某种直接映射时，反例应淘汰该候选；允许另找实现时，须另计站点、连线与时延，保持原电路的采样和交付时刻。

## 两个函数能否共用一个位置

- **AMD/Xilinx 7 系列。** `LUT6_2` 的 `O5` 取 `INIT[31:0]`，`O6` 可访问全部 64 位。因此固定引脚后，`I5=0` 时两输出必相等；把 `I5` 接高才可在其余五个输入上独立选两张表。两者离开 slice 的路径也不同，如 A 位的 `O6` 走 A，`O5` 走 AMUX。[UG953 2025.1 真值表](https://docs.amd.com/r/2025.1-English/ug953-vivado-7series-libraries/LUT6_2) · [UG474 v1.9 出口](https://docs.amd.com/r/en-US/ug474_7Series_CLB/Look-Up-Table?contentId=fHynlE0Iw~t5xKsGaanJSQ)
- **Altera Arria 10。** 普通模式的一个 ALM 可装两个五输入函数，至少共用 `dataa/datab` 两个输入；双六输入要求共用四个输入且组合函数相同。单六输入选 `datae0/dataf1` 时与选 `datae1/dataf0` 时，可接的寄存器组也不同。能驱动行、列或直连的输出有两个，寄存和未寄存结果会竞争出口。[§1.2.1 输入组合与寄存器](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/normal-mode) · [§1.1.6 输出](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/alm-output)

**判别。** `xor(a,b,c,d,e)` 和 `and(a,b,f,g,h)` 满足 ALM 的输入共享条件，不能直接装成一个 `LUT6_2`。把后者的 `b` 改为新信号 `i`，ALM 也应拒绝。再让 `O6` 求六输入异或、`O5` 求低五输入异或，逐行核对 64 种输入；只反转 `O5`，全零行即矛盾。即使逻辑匹配，也要给每个输出找到实际出口；不能让同一 ALM 的三个不同值同时各占一条直连。

**共享不等于全相同。** 7 系列一个 slice 的 CLK、CE、SR 和同步/异步选择共用，置位或清零及初值可逐寄存器选。两个触发器同钟同使能、共用同步 SR，分别置一和清零，应保留共放候选；只改一个为异步，不能原样共放。用两沿之间的复位脉冲区分两版。[UG474 v1.9 控制信号](https://docs.amd.com/r/en-US/ug474_7Series_CLB/Control-Signals)

## Efinix：逻辑占用后还能不能走线

Trion T20 的逻辑单元有四输入 LUT 或全加器及寄存器。Titanium Ti60 还可拆为共享两个输入的 3+2 输入 LUT；60,800 个 XLR 中只有 14,720 个可作八位移位寄存器。[T20 v5.7 第 6–7 页](https://www.efinixinc.com/docs/trion20-ds-v5.7.pdf#page=6) · [Ti60 v3.7 表 1 注 3](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=5)及[图 2](https://www.efinixinc.com/docs/titanium60-ds-v3.7.pdf#page=7)

按 [Efinix XLR 白皮书 v2.0 第 2–3 页](https://www.efinixinc.com/docs/wp-why-xlr-cell-is-a-big-deal-v2.0.pdf#page=3)，Ti60 的 62,016 LE 来自 `60,800 × 0.85 × 1.2`。15% 是估算布线预留，工具可调整，还可利用已放逻辑的 XLR 走线。不能把 LE 当坐标、把 15% 当硬分区，或认定每个 XLR 只能二选一。上述资料也没有列出每个位置允许共存的开关组合、时延和配置位。

**自造压力夹具，不是 Ti60 数据。** 设站点 A 的容量为 2，放逻辑 L、开穿越通道 X、开穿越通道 Y 各占 1。两条网分别只能走 X、Y，X 的干线分叉到两个负载只计一次。备用站点 B 可单独容纳 L。配置位互不重叠。

| 只改一个条件 | 独立预期 |
| --- | --- |
| 只用 X，L 固定在 A | 两个负载都通，A 恰好占满，整站互斥会误拒绝 |
| 再用 Y | 三项争两份，无解 |
| 解除固定 | 只有 L 在 B 可行 |
| 改 A 容量为 3 | L 在 A、B 均可行 |
| 禁止 L 与 Y 同站 | 只剩 L 在 B 可行 |

穷举 L 的位置与两通道的开关状态，对照实际占用、有效路径和信号值。只有容量、没有模式约束的算法会错判最后一项。通用求解器应能因布线冲突重选逻辑位置，并在撤销路径时保留其他负载仍在用的干线。

## DSP：端口宽度相符仍可能算错

- **DSP48E1。** 乘法器按 25×18 位补码产生 43 位积，寄存器复位优先于使能；`TWO24`、`FOUR12` 是加减分道，要求 `USE_MULT=NONE`。输入寄存器与级联寄存器的级数也受联立限制，如 `AREG=2` 时 `ACASCREG` 只能是 1 或 2。[UG479 v1.10 第 18 页](https://docs.amd.com/api/khub/documents/gu4oRPFEh_Pm2uaAlfY6Kg/content#page=18)及[表 2-3](https://docs.amd.com/api/khub/documents/gu4oRPFEh_Pm2uaAlfY6Kg/content#page=26)
- **Arria 10 GX 160。** 156 个可变精度块可作 312 个独立 18×19 或 156 个 27×27 乘法。双独立模式可用输入级联，但不支持 `chainin/chainout`；双乘相加模式可接累加链。27×27 启用预加器时不可再用输入级联。[§3.2 表 16](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/resources) · [§3.1 表 14–15 及注 3](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/supported-operational-modes-in-arria-10-devices?contentId=9vNrRH8gGev4LA~_B1N4rw)

**判别。** 给乘法器 25 位仅最高位置一和 18 位全一，补码积为 `2^24`，无符号积为 `2^42 − 2^24`。锁定输出寄存器，连续送不同积，插入禁能保持和禁能时复位，逐沿比对。另只切换预加器或分道模式，验证非法组合在映射时淘汰；拆到通用布线不能冒充要求的专用级联。

## 时钟：先决定能到哪，再核对频率与失锁

**覆盖与共享。** 7 系列 BUFR 驱动本区；BUFMR 可接本区及上下相邻区的 BUFR/BUFIO，输入受同 bank 指定 MRCC 限制。全局 BUFG 与 BUFH 共用区内 12 条水平时钟线。按适用型号固定一个区域，让 12 个独立 BUFG 输出已占满该区横线，再加独立 BUFH 就应失败，不能从别区借计数。[UG953 2025.1 BUFR](https://docs.amd.com/r/2025.1-English/ug953-vivado-7series-libraries/BUFR) · [BUFMR](https://docs.amd.com/r/2025.1-English/ug953-vivado-7series-libraries/BUFMR) · [UG472 v1.14 第 34 页注 1、4、7](https://docs.amd.com/api/khub/documents/1kFbRqzm2fhwGy~cLQG2yA/content#page=34)

**配置选择与运行期控制。** Arria 10 [GCLK](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/gclk-control-block) 可静态或动态选源，专用时钟输入之间切换限同一 I/O 或 HSSI bank；[RCLK](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/rclk-control-block) 只能静态选源，有使能也不能动态换源。[区域覆盖](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/regional-clock-networks)还随 bank 位置变化。

**同名 PLL 不能随意互换。** Arria 10 有面向收发器发送和参考时钟合成的 [fPLL](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/pll-usage)；驱动 LVDS 的 [I/O PLL 仅支持整数模式](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/guideline-use-plls-in-integer-pll-mode-for-lvds)。[LVDS 接收](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/guideline-i/o-pll-reference-clock-source-for-dpa-or-non-dpa-receiver)要求本 bank 专用参考脚，这一条不套给发送端；[SERDES 高速钟](https://docs.altera.com/r/docs/683461/current/arria-10-core-fabric-and-general-purpose-i/os-handbook/guideline-use-high-speed-clock-from-pll-to-clock-lvds-serdes-only)不能当普通逻辑时钟。

**同频不等于同一配置合法。** Artix-7、1.0 V、速度级 −1，取 100 MHz 输入、输入分频 1。反馈倍频 10、输出分频 10 和两者均为 5 都算出 100 MHz；前者 VCO 为 1,000 MHz，后者为 500 MHz，低于 800–1,600 MHz 窗口。还要按共享 VCO 联查各输出、鉴相频率、相位、占空比和反馈路径。[UG953 2025.1 PLLE2_BASE](https://docs.amd.com/r/2025.1-English/ug953-vivado-7series-libraries/PLLE2_BASE) · [DS181 v1.27.1 表 38](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=40)

**相同引脚名，停钟后结果相反。** 上述 PLLE2_BASE 输入停钟会撤销 `LOCKED`；[T20 v5.7 第 20–21 页](https://www.efinixinc.com/docs/trion20-ds-v5.7.pdf#page=20)规定输入钟中断时 `LOCKED` 保留原值，且它是异步信号。让两者先锁定、再停参考钟，以独立时间基准观察，不能把 `LOCKED=1` 当成仍有输出沿。T20 动态换源还要拉低 `RSTN` 至少 10 ns，待输入稳定再释放。数字回放可查复位次序和规定的状态变化；没有依据不能指定第几拍锁定，更不能据此签核硅上抖动或相噪。

## 从封装到专有硬核

**同一引脚只能按实际复用关系分配。** T20 的 WLCSP80 有 3 个 PLL，`PLL_TL0` 的第二外部参考入口不可用；BGA256 有 5 个 PLL，该入口可用 `GPIOL_75_PLLIN1`。选为参考脚后不能再分配给另一个独立 GPIO。BGA324 与 BGA400 都有 7 个 PLL 和 DDR 控制器，但前者有两收两发 MIPI D-PHY/CSI-2，后者没有。[T20 v5.7 表 2](https://www.efinixinc.com/docs/trion20-ds-v5.7.pdf#page=5) · [表 20–22](https://www.efinixinc.com/docs/trion20-ds-v5.7.pdf#page=22) · [表 123](https://www.efinixinc.com/docs/trion20-ds-v5.7.pdf#page=77)

**有硬块不等于链路可用。** XC7A35T 有一个 PCIe 块，但 CSG324 引出 0 路 GTP，CSG325 引出 4 路。要求片上 GTP 的 PCIe 链路应先排除前者，后者仍需核对通道、参考钟、复位和接线。[DS180 v2.6.1 表 4–5](https://docs.amd.com/api/khub/documents/2LByHkO~nSZXcei2D55fTg/content#page=3)

**接口合同不能替代硬核模型。** [AMD PG054 v3.3](https://docs.amd.com/r/en-US/pg054-7series-pcie/Common-Interface?contentId=HvrfOsBqX_wenB4~S41ujQ)的 `user_clk_out` 在 `user_reset_out` 释放后才保证稳定，能否交换包另看 `user_lnk_up`。[Arria 10 Avalon-ST PCIe 18.0 §5.2](https://docs.altera.com/r/docs/683647/18.0/arria-10-and-cyclone-10-gx-avalon-streaming-interface-for-pci-express-user-guide/avalon-st-tx-interface)中复位时 `tx_st_ready` 也可能为高；配置 `readyLatency=2` 时，第 n 拍的就绪指向第 n+2 拍的发送机会。分别注入未建链、复位中就绪、单拍就绪，检查应用侧是否提前交付。只得到接口资料时只能查边界；内部数字行为需要对应模式可执行模型，真实位流还需要可核验的配置与互连数据、独立解码和回放。缺哪一项就停在哪一项。
