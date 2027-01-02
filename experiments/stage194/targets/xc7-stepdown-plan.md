# 194 · 四个焊球中只用三个，为什么还要写 47 个未用 IOB？

2027-01-02 UTC，起点 `3459f72b`。沿用[原四焊球](xc7-io-plan.md)的 XC7A35T-CPG236-1、两输入电路、四种接法、种子 1，另交一份固定 **Bank 14 全部已用脚均为单端 LVCMOS18** 的静态描述。独立试用，不混用电平标准，不改原 LVCMOS33 包。沿用[同一报文](xc7-transport/README.md)，不包含 START，不能用于编程。

## 上游行为与风险

- [openXC7 bc9b2346](https://github.com/openXC7/nextpnr-xilinx/blob/bc9b234634cf80756b04ad4ea5f8e7a83293c425/xilinx/fasm.cc#L1216-L1635)对 HR 单端 LVCMOS18 的输入和输出都设置 STEPDOWN，双位置瓦片还会写对侧。保持输入无终端、无上拉、IN_ONLY；输出 4 mA、慢转换、无上拉。按[输入与驱动位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_liob33.db)核对真实名称；不能用 LVCMOS33 的驱动码只加一个 STEPDOWN 位。
- [fasm2frames c9f02d85](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L124-L268)由 [package_pins.csv](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/package_pins.csv)和 [part.json](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/part.json)确定 I/O 组，遇到非零 STEPDOWN 才对同组未用 IOB 补写，并设置[对应的 HCLK 四位](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_hclk_ioi3.db)。这里因所有可选站点均要求同一设置，直接写和补写的并集可表达为一组。已用脚不要求补写的混合模式不在本题内。E18 是 PUDC_B，也在该行集合中；不启用另一个[可选上拉](https://github.com/f4pga/prjxray/issues/1104)。
- [X-Ray #2574](https://github.com/f4pga/prjxray/issues/2574)报告 100T 的单位置别名越界仍成功；相关 [openXC7 修复](https://github.com/openXC7/prjxray/pull/155)不能证明同版本主线已修复。按[单位置映射](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/tile_segbits_alias.py#L34-L108)先减 `start_offset` 并拒绝局部字号越界。这里 U14 只能取 IOB_Y0，D17 只能取 IOB_Y1；故意错取会分别得到局部字号 −1 和 2，必须拒绝，不能绕回相邻位置。
- [组写条件](../../../docs/stage-191.md)由四个真实站点触发。46 个未建模信号通路的 IOB 及 HCLK 用具名配置资源定位，不虚构可用引脚。每一稿实际使用 M19 或 M18 中一个，同瓦片的另一个也是未用位置。组完整时共 50 个 IOB 位和 4 个 HCLK 位，Bank 34 的 W4、W5 及其 HCLK 不动；所有位置按[实际网格](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json)与料号核对。

## 判据

1. 在同一张图预留三个片内观察点，接在 A3、A5 和 LOGIC_OUTS_L8 处。先全用片内端点，应无任何组写；依次只用 K17、L17、M19、M18 中的一个，均须生成 54 位，保留唯一使用的实际路径与全部 64 行，回到全片内后恢复。不为其他 46 处增加可放置站点。运行 `device inspect --image` 核对实际值、传输状态和组来源。
2. 原电路直接与编制包都交付。按四种输入输出组合分别生成原函数和异或，另加最后撤回。与原 LVCMOS33 同次运行的同名稿比较，除 ECC 和报文校验，主帧只能相差 **58 位**：54 个 STEPDOWN 及两个输入各一处、输出两处的模式改变。PIP、真值和其他字段不变。独立读回以 X-Ray `bitread -C` 的 5,408 帧全部 101 个字为准，核对所有导线、输入、使能及 64 行，排除未经解释的置位。不能以 Xumi 编制包或路由报告推断期望。重排输入或交换输出不能改变被触发的 I/O 组。
3. 在带合法 ECC 与命令校验的故障副本中，删去一个未使用位置、一个边界别名、HCLK 或使能项，跨组污染，以及仅保留原 3.3 V 选码，均须被独立识别。另让一项未用资源缺失或错误引用，要求拒绝。无触发条件、各站点单触发、多个触发以及故障后的恢复独立计数。原始影像不连接板卡，保留未验证电气、速度角和启动行为。
4. GitHub Actions 选 `validation=pir`，在 `xc7_io`、`xc7_pads` 和 `xray.pads` 同修订通过后执行 `python3 -B -m experiments.stage194.targets.xc7_stepdown target/release/xumi "$RUNNER_TEMP/hardware/xc7-stepdown" "$RUNNER_TEMP/xray"`。固定源码和独立读回程序只给验收方，生产只见本次设计、器件数据和接脚。

## 首轮失败：故障注入不能覆盖整个第 50 字

[Actions 53269129715](https://github.com/DreamZora/xumi/actions/runs/53269129715) 的 `d5680148` 在 U14 故障处先报 `ECC 00400027` 而非 `IOB_X0Y0 STEPDOWN`。原始故障标准不变。追加针对故障生成器本身的判据：

- 使用同轮 `direct` 的原始字节。U14 在 FAR `0x00400027`、字 0 位 31，配置序号 9,306,160。地址前面有 1,532 + 1,320 + 39 个实帧、四个补帧；位于 FDRI 的第 1,169,580 字节及整条命令流的第 1,169,640 字节（从零开始）。同帧字 50 的位 14、15、16 是 HCLK 数据，改 U14 后必须保持 1。
- 字 50 的低 13 位才是 ECC。修改同一字的高位时既要保留其他数据位，也要能清除旧 ECC 中不再需要的 1。分别注入四个 HCLK 位置、两个单位置、M18、E18、另一组和各电压及使能故障。另测跨区、同帧多位和重复翻转恢复；故障工具不能误改补帧、其他数据或非 CRC 命令。
- 先重新解析全部命令、逐帧 ECC 与补帧；以独立的原件和改件数据位对称差逐项核对故障位置，再按原名核对第一处语义差异。以完整故障集恢复原始字节。只改对照程序，不改器件、生产编码器或已提交的旧结论。
