# 194 · 从 CPG236 焊球到表再回焊球

2027-01-02 UTC · 输入起点 `2aeb7983`，保持 Xumi 实现 `0869eb99`，按[同一全地址几何](xc7-bank-check.md)只增加器件数据、接脚、电路和独立核对。这是公开回归，不是保留题。

## 接线与码字

- 使用 [X-Ray DB 0a0addedd73e7e4139d52a6d8db4258763e0f1f3](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7)（CC0），`xc7a35tcpg236-1` 的 [package_pins.csv](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/package_pins.csv) 给出同一 14 组中的 K17、L17、M19、M18，对应 X0Y25～28。K17 与 L17 是输入；M19 和 M18 二选一输出。均按普通单端数据脚，不能推断板上时钟或电压。输入声明 LVCMOS33、IN_ONLY、无上拉及无片内终端；输出声明 LVCMOS33、4 mA、慢转换及无上拉。按 [UG953 OBUFT](https://docs.amd.com/r/en-US/ug953-vivado-7series-libraries/OBUFT) 低电平驱动；从 HARD0 经 GFAN1、IMUX_L15、T1 走到 T，不能只看数据 D1。
- 两路输入经过 ILOGIC 直通和各自的 `LOGIC_OUTS_L18`，用 EE2 送到 X2；高一行的输入再经 SL1，按选择位连接到 A3、A5。输出取 SLICE_X1Y25 的 A6LUT O6，经过 `LOGIC_OUTS_L8`、WW2、NN2，向 M18 时再经 NR1，经过 IMUX_L34、OLOGIC D1 到 O。对照 `tilegrid` 实际坐标和 `tileconn` 的每个连续别名，包括跨 CMT 和列界。逐项核实有向 PIP、选择位和常通条件，不用线名替代连接。
- 原始函数 `a & !b`，切换为 `a ^ b`，交换输入或改输出脚并撤回。独立读取全部 5,408 个 101 字帧、六区的 12 个垫帧和 ECC，逐个确认所有额外置位、输入驱动、输出选择和 64 行真值。核验 K17、L17 四种电平和 A1、A2、A4、A6 全部 16 种取值，四种接法、两版逻辑都要通过。编制包与直接数据对照，不允许宿主代码生成生产输入。原生拒绝错封装和断路，恢复后镜像、网表、布局应逐字节相同。

## 哪些故障要单独检出

1. [X-Ray #2082](https://github.com/f4pga/prjxray/issues/2082) 报告 Kintex 的瓦片名与类型风险，不假定已在 Artix 发生。逐脚从封装表查实物位置、禁止位置、物理瓦片类型和引脚；单改站点归属必须失败。IOB33S 对应的物理子位置 0 反而写 `IOB_Y1`，不能把两者混用。
2. [openXC7 bc9b2346 的直通配置](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L153-L186)表明仅有伪 PIP 不能决定每个模式字段。输入用直接 D 而非 DDLY，不给直通额外占用 IFF 的同步/异步复位字段。输出用 D1、OQUSED、TQ.BUF 和非反相 T1。[同一实现的 I/O 模式](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L1208-L1619)指出了 12 mA 名称歧义和 HR 输入被误配输出转换速度的问题。本题选无此歧义的 4 mA，输入不补 SLEW。修改驱动强度、改直通为延迟、断开输出使能、改一行 LUT 或换合法但错误的选源，即使重算 ECC 也必须检出。
3. [组级补写反例](../../../docs/studies/pir-regressions.md)要求分开未启用与写零；只有明确需要的零才进入写集合。本题未使用要求 STEPDOWN 的电平标准，不替整组生成其他设置。[PUDC_B 上拉](https://github.com/f4pga/prjxray/issues/1104)不是本题功能，不猜料号默认值。保留未覆盖区域和时序缺项；输出仅是 FDRI 载荷，不含启动命令、其他外围和电气签核，**不可烧写**。

GitHub Actions 使用现有 `validation=pir` 的 Linux、bubblewrap 和 Python 3.11+ 环境；按新目录执行 `python3 -B -m experiments.stage194.targets.xc7_io target/release/xumi "$RUNNER_TEMP/hardware/xc7-io"`，检查 `report.json`、拒绝与恢复原件。
