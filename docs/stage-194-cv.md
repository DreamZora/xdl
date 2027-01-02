# Cyclone V：从内部时钟选源读回真实配置位

2027-01-01 · [隔离运行方法](../experiments/stage194/targets/cv-select/README.md) · [交付前登记](../experiments/stage194/targets/cv-select-plan.md) · [料号与旧表风险](stage-194-targets.md#cyclone-v-se-5cseba6u23i7仅-fpga)

**要检查一次换接是否真的发生，读回四字节中的输入选择码。** [双源设计](../experiments/stage194/targets/cv-select/pair.xum)让两个输出分别反相跟随输入；[绑定](../experiments/stage194/targets/cv-select/pins.json)把输入放在 `RCLK.000.018.0018`、`RCLK.000.018.0021` 的输出，观察点放在 `HCLK.000.018.0000`、`HCLK.016.018.0000` 的输出。要换成共用一个扇区，则用[单源扇出](../experiments/stage194/targets/cv-select/fork_pair.xum)代替两个反相器。

[原数据窗](../experiments/stage194/targets/cv-window/device.toml)核实每个水平选择器的 25 个入口和四段的驱动极性，但没有可从设计绑定的边界。[本次投影](../experiments/stage194/targets/cv-select/device.toml)给出起点与终点，采用同一扇区三种互斥的反相模式。它们的独占资源、输出导体相同，输入导体和五个配置位的写值不同。第一级缓冲不反相，第二级和水平选择器各反相一次。因而下游两次反相抵消，输出仍然是输入的反相。

只纳入能从六个起点跟踪的两路 SCLKB2，读回时仍查完整的 25 路，选到范围外就拒绝。使用 `bit` 观察两种电平，未模拟时钟抖动、占空比和切换瞬态。**所有边界都是片内节点，不是 5CSEBA6U23I7 的 U23 封装脚。** 局部配置不含窗外位、校验和完整传输包，不能下载到器件。

## 字节怎样对应配置存储器

四字节按低位在前组成一个观察字。同一字段的位号按 [Mistral 模式表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-rpats.cc)的坐标顺序排列，不是 RBF 的字节顺序。字段默认码均无有效源。

| 观察位 | 节点 | CRAM 位坐标，按位号升序 | 默认 | 双源 | 只换输出 | 只用 .0018 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 0…4 | SCLK0 | (1472…1476,1156) | 16 | 2 | 2 | 2 |
| 5…9 | SCLK1 | (1472…1476,1070) | 16 | 4 | 4 | 16 |
| 10…20 | HCLK0 | (1472,1631…1635)，(1473,1630…1635) | 544 | 130 | 6 | 130 |
| 21…31 | HCLK16 | (1474,1631…1635)，(1475,1630…1635) | 544 | 6 | 130 | 130 |

[独立读取器](../experiments/stage194/targets/cv_select.py)仅以交付字节和重新读取的 Mistral 表追踪连接，不用网表判断输出。先从 HCLK 反查 SCLKB2 的真实入口，再经过两级缓冲定位 SCLK；最后读扇区来源。按[固定驱动判据](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-inv.cc#L90-L108)核对四段的相位。输出电平与工程要求逐个比较，未选中的字段也必须等于默认码。

## 实测：36 个不同配置，撤回后逐字节一致

[Actions 53193839538](https://github.com/DreamZora/xumi/actions/runs/53193839538/job/164725143512) 使用 Ubuntu 26.04、Rust 1.99.0、[Xumi 0.1.0-alpha.1 release，修订 4760f578](https://github.com/DreamZora/xumi/tree/4760f57888783693edaaee9c65649a2c393da4162f5944a34fd3da179ad4188d)。[实际交付](../experiments/stage194/evidence/actions-53193839538/cv-window.json#L297-L1277)包括单源到单侧 12 组、单源扇出 6 组、两源分别到两侧 18 组，另将原示例恢复一次。每组分别在隔离环境中读取原声明和编制包，镜像、电路和布局一致。共 `(36 + 1) × 2 = 74` 次交付，每次独立枚举 64 种边界电平。

- 示例双源为 `82 08 c2 00`，交换水平输出为 `82 18 40 10`，只将 .0018 分发到两侧为 `02 0a 42 10`。单源到一侧选择 3 条边，扇出选择 4 条而非 6 条；两路独立时才是 6 条。所选边均未提供延时。
- [逐位反例](../experiments/stage194/evidence/actions-53193839538/cv-window.json#L1384-L1577)检出 32 次单比特破坏，四组分别为 5、5、11、11 次无效码。另注入[合法却错接的码](../experiments/stage194/evidence/actions-53193839538/cv-window.json#L61-L65)：把 HCLK0 从码 130 改为 6 就会和 HCLK16 共用 .0021。在按字典序排列的六个输入中，直到第 16 行（从 0 开始，只有 .0018 置一）才首次暴露，HCLK0 应为 0，实际为 1。
- [生产侧拒绝](../experiments/stage194/evidence/actions-53193839538/cv-window.json#L1578-L1588)覆盖两个扇区分别争用、第二级极性错误、水平出口断路、错绑 U23 和缺场景强制时序二级。拒绝时未发布产物；恢复原输入后两种入口均重新交付 `82 08 c2 00`。

报告顶层的 `native_port` 和 `image_replay` 仍指完整料号和 RBF，二者均未执行。局部读回看 `selector_projection`；其 `deliveries` 最后一条是恢复，不能重复计入 36 个不同配置。

## 从 V11 能追到哪一路

后续[外围与核心联合交付](stage-194-cv-periphery.md)已从 PRAM 读出第 2、5 路实际选择，驱动器极性仍未知。下面的未纳入说明只指原来的四字节窗口。

[U23 封装表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pkg.txt#L742)把 V11 绑定到 `GPIO.032.000.0`。[相邻端口](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-p2p.txt#L3013-L3020)和[扇区入口表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-cmux.txt#L73-L79)都列出 `GPIO.032.000.0:COMBOUT → CMUXCR.005.000:CLKPIN.0`。同一个 GPIO 也到其他时钟控制器，编号未必相同。例如 CMUXVG.042.000 的入口是 CLKPIN.1，不能把 .1 移植到这个角落。

[局部路由表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-p2r.txt#L1-L3)把上述两个 RCLK 起点分别接到 CMUXCR 的第 2、5 路输出。[输入选择表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/gendoc/cmuxcr-links.rst#L20)中值 8 选 CLKPIN_SEL.0；[字段定义](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/cmuxc-mux.txt#L1-L24)又区分 CLKPIN.0、CLKPIN.2。按[外围配置分区](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/sx120f-pram.txt#L1)和[位序](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-bmux.cc#L221-L233)，这几组字段在 PRAM 第 0 列：

| 片内入口 | 输出路号 | CLKPIN_SEL_0 | INPUT_SEL，从低位到高位 | ENABLE_REGISTER_MODE，从低位到高位 |
| --- | ---: | ---: | --- | --- |
| RCLK.000.018.0018 | 2 | 20 | 37、31、29、44 | 9、17 |
| RCLK.000.018.0021 | 5 | 56 | 35、27、24、47 | 19、18 |

这是**未纳入本轮交付**的上游控制关系。这两路并不天然独立：如果都选 V11，那么两个扇区会跟随同一个物理时钟。缺少 GPIO 模式、时钟使能和实际通路时序时，不能把六个内部电平当作板上可独立驱动的六个时钟。

## 未压缩 RBF 中应该查哪里

以下是由 [Mistral 665cb3c2 的 SX120F 几何](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L32-L52)及其 [RBF 读取](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L44-L108)和[写入顺序](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L143-L189)推导的核对位置，未用 Quartus 输出文件验证。只适用于该实现的**未压缩**布局，文件和字节内的位号均从零开始。不能将这些偏移直接套在压缩流上。

- 前缀：每个 PRAM 块有 `(227 + 2) × 4 = 916` 字节。最长 PRAM 列有 9,669 位，需 `ceil(9669 / 227) = 43` 块。ORAM 占 1,020 字节，所以第一列 CRAM 从字节 `1020 + 43 × 916 = 40408` 起。
- 列内：CRAM 尺寸为 7,605 × 7,024 位。填充 48 位，每列 `(7024 + 256 + 48) / 8 = 916` 字节。对以上各 `(x, y)`，令 `(q, r) = divmod(y + 16, 220)`。列内位号为 `p = 224 + (31 − q) + 32 × r`。因此文件字节号为 `40408 + 916 × x + floor(p / 8)`，字节内位号为 `p mod 8`。
- 例：观察位 1 对应 (1473,1156)，落在字节 1,389,995 的第 2 位；观察位 7 对应 (1474,1070)，落在字节 1,391,447 的第 3 位。二者在双源观察字的同一字节，在未压缩全片文件中相隔 1,452 字节。

要把这些局部检查扩展到真实器件，还需核实 U23 入口到扇区及水平分支到实际时钟消费者的选择、引脚和延迟，处理全片默认值、未用资源、PRAM/ORAM、校验与传输，另从完整 RBF 恢复端到端行为。内部导体和这 32 位不能替代完整器件迁移、时序签核或厂商计时。
