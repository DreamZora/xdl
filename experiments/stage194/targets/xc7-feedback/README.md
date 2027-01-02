# 从 L17 的时钟到 M19 的寄存输出

2027-01-02 UTC · 实验起点 `310d2fcd`，原生算法与 [`d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) 同版。沿用 [Bank 14 的 54 位组写](../xc7-stepdown-plan.md)，[X-Ray 数据库 0a0addedd73e7e4139d52a6d8db4258763e0f1f3](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)（CC0 1.0）、[bitread c9f02d85](../xray/README.md) 和 [openXC7 bc9b2346](https://github.com/openXC7/nextpnr-xilinx/tree/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx)。保留 CPG236 −1、同组单端 LVCMOS18、驱动 4 mA、慢转换。配置字流**无 START，不得下载**。不填补器件时延或未测电气性质。

## 先验条件

- 同一份 schema 2 数据，L17（MRCC P）接时钟，K17 接普通数据或高有效同步控制；M19、M18 两种结果去向。主线走 `HCLK_CMT_CCIO0 → MUX_CLK_0 → CLK_HROW_CK_IN_L0`，可直入 BUFHCE_X0Y8，亦可经 CASCO0、BUFGCTRL_X0Y0.I0、GCLK0、Y38 的 REBUF 再入同一 BUFHCE。只改禁止通路的板级约束，分别检验两路。独立核对 IN、OUT 导体、全部有向选源、区域 CE 的实际默认驱动、备用全局网，不能把 HROW 所在的两个半区假定在同一个网格 y。同一主干不得两头同时驱动。
- 在 SLICE_X1Y25 上让 `AFF` 选择 A6LUT.O6，反相后反馈，`AQ` 同时经 LOGIC_OUTS_L0 和 IMUX_L0 回到 A3，再经 WW2BEG0 送回焊球。**不能让原 LUT.O6 直出冒充寄存输出。** 按 [UG474 的同片控制](https://docs.amd.com/r/en-US/ug474_7Series_CLB/Control-Signals)及[上游模式](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L805-L941)检查两种沿、同步高有效复位/置位、时钟反向、ZRST 与 ZINI。另在 K17 改到 A5，把同步控制放入真值表，比较同一沿强制已知后的状态；普通无复位 FF 在初次确定前保持语言的未知值，不把物理 INIT 当成语言保证。每种接线均从 64 个实际行求出方程，先用外部程序解出的 5,408 帧回放，再对账原生站点和开关。
- 预期：`!q` 的 A3 是地址位 2，掩码 `0f0f0f0f0f0f0f0f`。A5 做清零或置一时分别为 `00000f0f00000f0f` 或 `ffff0f0fffff0f0f`，两表相差 32 位。只反转采样沿应只改一个数据位；只改专用同步复位值时 ZRST 切换，实物候选的默认 INIT 分别按 0 和 1 编码。测试冷启动未知、第一拍强制、沿间改控制、停高、停低、同沿反相、换焊球、换路线和撤回。禁止全部时钟或反馈入口、错误输出必须拒绝；同一包直接交付与编制交付结果应相同。

## 不能从通路存在推断时钟会动

[上游 #177](https://github.com/openXC7/nextpnr-xilinx/issues/177)涉及 BUFHCE 直通过程中的使能绑定。输入接通仍需核对 [CE 驱动、ZINV_CE 及模式](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L300-L345)；全局走法另查 [BUFGCTRL 直通](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/pack_clocking_xc7.cc#L65-L80)的 CE、S、IGNORE 和未用的相邻槽。禁用上方重复配置，防止[错误激活未绑定槽](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L428-L463)。不采用 [BUFR 捷径](https://github.com/openXC7/nextpnr/pull/1)，不能拿启用 HCLK 的成功替代全局支路复验。

仅经 Y38 的 GCLK0，按 [X-Ray 的相邻段标注](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/fuzzers/043-clk-rebuf-pips/generate.py#L44-L79)观察 Y65.ABOVE、Y38 两侧、Y13.BELOW 四个使能；[openXC7](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L2273-L2305)对整列六处共写十二位。两者是不同的配置策略。保留多写八位的差集和反例，不据外部程序能读回判断哪种为硅上必需。ECC、命令 CRC 均正确的条件下，单改 CE、REBUF 方向、O6 输入、FF 初态、采样沿、反馈源、输出、表行都要检出。撤回后逐字节一致。仅覆盖已知位置与通路，保留时钟上电和器件签核缺项。
