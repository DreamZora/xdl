# 194 · 空脚和已用脚不能共用一个默认值

2027-01-02 UTC · 工程基线 `310d2fcd`，沿用 [Xumi d1bfd340 的物理入口](../../../docs/stage-184-197.md)、[上一轮 7,007,204 字节传输](../../../docs/stage-194-cv-options.md)及固定的 Mistral `665cb3c2`。仅核对 SX120F、U23、5CSEBA6U23I7 的局部配置，不用于下载。

## 先分清三个编号

- [封装表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pkg.txt)中 672 个球有 349 行带 `gpio:`，其中 34 行实际属于 JTAG 或专有编程脚。与[裸片 I/O 类型](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-iob.txt)逐槽求交：118 组四槽中 315 个有封装匹配，157 个未键合。有匹配的 315 个中 170 带 HPS 标记，不能把 315 当用户可用脚数。不得仅按 `gpio:` 所在列、时延是否存在或 HPS 标签筛选。
- [PRAM 表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pram.txt)每块 191 位，普通 46 块、带 SERDES 标志 72 块。[字段](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/gpio-mux.txt)共定义 19,306 个不同位置，保留剩余的 3,232 个空白位，不推定其硅上用途。[映射器](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/generator/iob.cc#L10-L95)把 SERDES 标志放在位 24，独立的 `- 1` 变体放在位 25。按[初值规则](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-bmux.cc#L123-L176)，有球时驱动关闭且弱上拉开启；无球时上拉关闭、驱动码 `PROG_GND=000ff`。仅 (89,43)、(89,66) 的八槽取 NVR_LOW，另每块 VOD_LEVEL=MED 对应偏移 15。故预期空闲时置一 `315 + 157×8 + 8 + 118 = 1697` 个 GPIO 位。用原包只留零的稿作为负例。
- 只接入 3B 的 V11、W11、V12、W12 和 4A 的 Y13、AA13、Y15、AA15。按[上游输入配置](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/mistral/bitstream.cc#L88-L111)使用时关闭对应弱上拉，两个 OEIN 反相位分别为 0、1。[上游未实现全部时钟入口](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/mistral/globals.cc#L28-L38)，不拿它作为引脚到内部的参考，不从 OEIN 的命名猜输出电气行为。依据 [CMUXCR.005.000 输入表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-cmux.txt#L73-L79)和[六处预选字段](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/cmuxc-mux.txt)，主选 8、9、10、11 分别选 CLKPIN 或 NCLKPIN 两组预选。**第 3 路的 CLKPIN_SEL_1 与 NCLKPIN_SEL_1 同为 49**，同一位置只写一次，按主选择判断是哪一组，不将它作为两位。V11、Y13 上拉在文件中分别是字节 24,380 位 1 和字节 33,772 位 2，独立检查换列和错沿。

## 正例、反例和恢复

1. 一份静态数据包，隔离区直接交给 Xumi。八个输入各自单独扇出到六个观察点，逐条比对 48 种接法和未用位置。另交付两路分别使用不同来源和互换入口、撤回、未用角落的原时钟对。检查每个位置恢复正确的默认值，显式零也查，不能仅计置一总量。新设计的输入端仍在 GPIO 组合输出观察点，不假定后级驱动极性。
2. 用独立表查出全部 GPIO 初值，再从实际 RBF 逐条恢复八个候选的弱上拉、OEIN 和六输出的主选、预选、使能与选源历史。不得读原生布局去决定期望，解码之后才核对实际路径。每份先检查长度、选项、帧校验及不变部分，之后单独让 [mistral-cv comp](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/mistral-cv/main.cc#L729-L870)按声明产生对照，逐位比对上述字段，另用 `diff` 定位换脚差异。原生生产不读取 Mistral 生成的任何镜像，不能从空白芯片复制默认载荷。
3. 按[组写与默认状态风险](../../../docs/studies/pir-regressions.md)，故意移除一个必要来源、改坏一个未用槽的驱动或上拉、交换两种主选和预选、翻转同位选择，重算校验后仍须独立检出。换成错料号、缺少输入路径的稿不可交付；撤回后原图、电路和字节全部恢复。[Mistral #17](https://github.com/Ravenslofty/mistral/issues/17)最终定位在另一型号的 IDCODE，不能照搬其值，也不能将工具往返当作硬件启动或厂家时序。

复跑在 Actions 的 `pir` 中紧跟同版 `cv-options/check.sh`，读取该次上游检出和独立构建目录。未覆盖的 GPIO 内部行为、DQS16、HMC、额外时钟和芯片启动仍须另验。
