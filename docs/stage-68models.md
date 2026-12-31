# 68c　HX1K 模型来源和最小延迟的适用条件

**可补入全局时钟网络的频率、脉宽限制和偏斜预算。保持与板级 I/O 仍不能签核。** 对 [66a](stage-66route.md) 的三份 HX1K-TQ144 布线分别复核 181 条同域路径，再对写入硬块的 25 条直接路径逐级追溯。将手册给出的全局偏斜上界作为不利预算，三次最小建立余量估计为发送域 +4831 ps、接收域 +14929 ps。采用开源表格的最小值做敏感性分析时，写数据的最小差额只剩约 95 ps。

[事前判据](../experiments/stage68models/README.md) `c5495c73` 限定在相同器件、工具和已核对的布局。厂商手册、工具实现和导出文件分别核对。以下局部对照不改变 [RAM 扩展任务](stage-66.md#扩展包任务与结果)的状态。

## 时钟限制能用在哪里

[Lattice iCE40 LP/HX Family Data Sheet，FPGA-DS-02029-4.3，第 34 页表 4.26](https://www.latticesemi.com/api/document/download?id=49312#page=34) 的商业时序条件为 85 °C、1.14 V。全局缓冲时钟的频率上限为 275 MHz，脉宽至少 880 ps。HX1K 的器件内全局时钟偏斜上界为 **727 ps**。表中另列的 300 ps 用于 HX4K 和 HX8K，696 ps 则是 HX1K 同一 I/O 组内的数据偏斜。三者不能替换。

实际两根主钟分别经未寄存的输入、布线网络和一个全局缓冲到达 8、59 个时钟脚。余下的全局缓冲用于读使能。SDF 从输入缓冲内侧算起，两根钟的三段时延都为 700、617、308 ps。相同的工具值不能确定实际时钟到达差。对同域的 33 和 148 条路径，按[第 66 阶段逐脚模型](stage-66paths.md)算得的建立余量各扣 **一次** 727 ps。两根不同的主钟没有已知相位关系，跨域的两条路径不套用这个预算。

| 布线 | 发送域原估计 / 加偏斜预算后，ps | 接收域原估计 / 加偏斜预算后，ps | 已知问题 |
| --- | ---: | ---: | --- |
| 41 | +5586 / +4859 | +16559 / +15832 | 覆盖不完整 |
| 42 | +5558 / +4831 | +15656 / +14929 | 覆盖不完整 |
| 43 | +5558 / +4831 | +16559 / +15832 | 覆盖不完整 |
| 41，发送周期改为 1 ns 并重新布线 | −3414 / −4141 | +16559 / +15832 | 发送域 33 条负裕量，另违反频率及脉宽限制 |

最后一组的发送频率为 1000 MHz，按默认半周期波形，高低电平各 500 ps。正常两根钟为 100 和 50 MHz，高低电平各 5 和 10 ns。这只检查名义波形，没有测量输入畸变、板上抖动和各负载的偏斜。所有同域最慢路径仍含寄存器使能的估计值。

## 最小延迟能追溯到哪一步

[构建脚本](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/CMakeLists.txt#L61-L66)把 HX 表作为 fast 输入，LP 表作为 slow 输入。[HX1K 选择 fast](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L95)，这里区分的是器件系列。[数据库生成器](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L231-L248)只保留两种转换中较大的最大值。[交换点查询](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.h#L754-L761)也只读相应系列的一个数。每份 SDF 的 426 条互连均只有一个重复值。用 LP 的表或把 SDF 的首列直接当成 HX 的最小路径都缺少依据。

[逐开关追溯](../experiments/stage68models/switches.py) `a112eaf9` 从硬块 WADDR、WDATA、WCLKE 物理脚所在的线网出发，沿 `ROUTING` 反查到实际发射寄存器位置。按[工具的选表规则](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L412-L493)，每级取两种转换最大值的较大者，转为整数 ps 后求和。三个种子各 25 条与 SDF 一致。种子 42 有 3 条写数据线使用 LUT 直通，额外计入 LUT 延迟，并单列无独立时延的输入置换。

[IceStorm 的采集脚本](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings.py#L206-L249)会归并来源 SDF 的实例。[原表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx1k.txt)的最小值列可作局部对照。对 25 条直接路径，在假定时钟到 Q 最小值为 434.067 ps 且使用相应脚最大保持要求时，所需的数据互连下限为 `727 + 保持要求 − 434.067`。逐级选两种转换较小的首列，再将其和减去该下限。

| 写脚 | 每份路径 | 所需下限，ps | 种子 41 最小差额，ps | 42 | 43 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 地址 | 8 | 328.0003 | +94.7927 | +337.1937 | +94.7927 |
| 数据 | 16 | 328.0003 | +94.7927 | +94.7927 | +94.7927 |
| 时钟使能 | 1 | 320.2855 | +897.3585 | +1167.9465 | +897.3585 |

例如种子 41 的 WDATA_0 经 LocalMux 和 InMux。整数最大值之和为 329 + 259 = 588 ps，首列较小值之和为 248.039 + 174.754 = 422.793 ps。减去 328.0003 ps 得 94.7927 ps。**此数值是条件差额。** 无法证明这些表项、手册偏斜和实际互连的最短传播在匹配工艺条件下构成有保证的界。表项还受线段选型和置换未独立建模影响。保持裕量留空。

## 仍缺哪些条件

- **焊盘和接口。** 手册表 4.26 的通用 I/O 数据对应 LVCMOS 2.5 V、0 pF。无 PLL 时的时钟到输出、输入建立和保持值针对 PIO 寄存器。实际 31 个输入和 34 个输出均未寄存，工具把这类端口当作[时序起止点](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1032-L1061)。[IO_PAD 表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx1k.txt#L34-L40)中输入两种转换分别为 590 和 540 ps，输出为 2291.5 和 2353.2 ps，每种转换的三列相同。输出使能甚至有三行同名记录。[PRE_IO](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx1k.txt#L116-L156)另有内部延迟。保留各项原值，未断言封装、负载和外部电路条件匹配。
- **寄存器控制。** 每份有 36 个 CEN、23 个 SR 接收脚，对应 96 和 23 对动态路径。23 对 SR 均来自外部输入，采用同步模式。[开源表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_hx1k.txt#L50-L79)给出 SR 上升、下降沿建立值第三列分别为 203.39 和 140.269 ps，保持值第三列为 −179.124 和 −197.429 ps。保留负号及原列序，未改作异步恢复与移除。CEN 两沿的建立、保持均全零，不能据此删除[工具的 100 ps 估计](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1110-L1152)后判定通过。
- **RAM 保持。** 50 个动态脚中，25 个直写脚做了上述估算，另 9 个读地址和读使能来自输入，缺接口模型。16 个掩码脚的两种数据沿保持值仍全零，见[逐脚原库核对](stage-66arcs.md)。尚需匹配模式的独立保持要求及对应最小路径数据。

## 从仓库根复测

[归档](../experiments/stage68models/results.json) `255aa2c9` 保留每组最小差额路径、全部 25 条路径摘要、原值和缺口。三份正常布局和一份违反目标的布局分别做 8 次变异，覆盖换型号、引脚模式、异步 SR、捏造最小互连值、删线、伪填保持裕量、漏掉掩码零值和改动交换点最大值。另独立拒绝一次缺库和一次摘要变化。正常与违例组都保留模型缺口。

```sh
python3 -m unittest discover -s experiments/stage68models -t .
cargo build --locked --release --bin xumi
python3 -m experiments.stage68models --compiler target/release/xumi --compare
```

单测使用归档。完整复建需 [66a 工具和环境](stage-66route.md)，包括 `XUMI_ICE_ROOT`。已有该阶段整套产物可加 `--routes "$work"`，目录需保留三个种子及 `violated` 的原始网表、SDF、报告和日志。运行时不访问网络。

[来源校验](../experiments/stage68models/sources.py) `721c289f` 另支持 `--sources "$dir"`。按归档 `sources` 中的文件名和 URL 将原始 PDF、固定版本的 nextpnr 与 IceStorm 文件放在同一目录。校验七个 SHA-256，使用 Poppler 的 `pdftotext -layout` 重读手册第 34 页。此次实际核对的文件摘要以归档为准，若厂商替换同一网址下的手册则须先复核版本与适用条件。普通复建使用已核对的手册数值及本机匹配的原库。
