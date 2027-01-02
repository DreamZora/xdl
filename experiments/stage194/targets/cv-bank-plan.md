# 194 · 从 3 个局部字恢复到同一张 SX120F 列图

2027-01-02 UTC。输入基线 `2aeb7983`，Xumi 原生实现与制包入口 `0869eb99`。目标 `5CSEBA6U23I7` 的 FPGA 部分，沿用[料号、旧表及来源锁](plan.md)。公开回归，不计新保留题。只复用 [Mistral 665cb3c2](https://github.com/Ravenslofty/mistral/tree/665cb3c249458018d34f9edac6fdccd43fe797c4) 普通未压缩 CRAM 数据排列与器件事实，BSD-3-Clause 声明随数据保留；Xumi 不调用该工具。

## 先固定字节含义

[几何](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L32-L52)中 `sx120f` 为 7,605 列、7,024 行，帧参数 227。按[普通写入](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L143-L200)逐列取第 28 至 907 字节（含），不包含各列的头和两个校验域。每列有 220 个 32 位小端字，实发 880 字节，共 **6,692,400 字节**。逻辑物理坐标只在 `0 ≤ x < 7605`、`32 ≤ y < 7024` 内可映射。列内取 `(q,r) = divmod(y+16, 220)`，第 r 字的位 `31−q`。首 48 个未使用位置是每列前 48 个字的最高位，不是开头 6 个零字节。

- (1473,1156) 与 (1474,1070) 分别为本载荷字节 1,296,531 位 2、1,297,947 位 3。原理和含头的文件位置见[原手算](../../../docs/stage-194-cv.md#未压缩-rbf-中应该查哪里)。用入列后的完整镜像逐条反查，不能把之前的四字节、60 字节、19 字节简单拼接。
- 未知区留零仅是观察口径；不承诺上电值。区别[上游修正的压缩尾段与 ORAM](https://github.com/Ravenslofty/mistral/commit/e48ce11bcd1007083f41db9cf1e5d0040cc15a65)和本次裸列。未实现 ORAM/PRAM、列标记、EDCRC、CRC16、尾部与未用资源的全部配置，不得将长度或解码成功推为可启动位流。[Mistral #17](https://github.com/Ravenslofty/mistral/issues/17)是另一型号可出文件却不工作的用户记录，不用其外围或默认值。不涉及保护机制。
- [上游 #28](https://github.com/Ravenslofty/mistral/issues/28) 和 [修复](https://github.com/Ravenslofty/mistral/commit/665cb3c249458018d34f9edac6fdccd43fe797c4)区分 LAB 内部时钟选源与反相，本轮不借它推导 GIN 到 ALM 或时钟消费者的行为。沿用[模式 6 空槽](cv-plan.md)、[LAB/MLAB 差异](cv-logic-plan.md)和[反向有源负载](cv-logic-link-plan.md)核验；接线方向、占用、校验与[未写和写零](../../../docs/studies/pir-regressions.md)分别判定。

## 先定如何区分三类电路

1. 单个显式静态描述，编制一次。按原有地址输入和内部电平观察，主端口不互相虚接。只交同一编制包、原 Xumi 源码、片内接脚和数值参数；种子 1。用[独立读取器](cv_window.py)重新读锁定资料核对料号、线、物理选择位及极性，不把生产包内容当作预期。逻辑单元共 150 个地址（含未选位置），时钟与数据选择共 138 个地址，其中横向/扇区时钟的 32 位两工程共用。检查所有 288 位的物理身份和冲突，列顺序、完整长度、非活动区也要核对。
2. 原 `pair.xum` 取两路片内 GCLK 的输出，接至两个 HCLK 观察口，各一次反相；交换水平输出时只变这两组选择位，另恢复。查两组可见实源、断开的槽及旧反例。原跨区稿所用的两条 RCLK → SCLK 按反相路由建模，其余四条按固定反相逻辑建模，不把同一选码同时挂到两种驱动。两种表示不等于允许任意互换。核对 64 个电平组合，不推断动态切换。
3. `split_match.xum` 在 ALM 0 的 `KEY=9 → 25` 只改两个位，分别为 (1509,1631) 与 (1519,1631)。换至 ALM 5 核对相反的行方向。逐稿独立枚举 256 行，核对两张五输入表和未用选择器的默认码。
4. `crossing.xum` 同时穿越相反方向的 H3 及两条水平钟分支。换时钟输入后只改两个 HCLK 字段；再换 GIN 入口只改一组 H3，核对 16 种输入、实际 25 跳及共享干线。按真实默认码反查，允许 0 作为实际码或默认值，不用 0 猜导通。
5. 原稿、改稿与撤回交替运行，三个工程的布局、逻辑和全列镜像分别恢复。另测交换扇区时钟源或非法码、ALM 真值破坏、合法但绕开跨区线的码、未用区域额外置位及截短列。给另一型号引脚表、删掉必经开关应拒绝且没有半包。独立读回前不查布局。以[裸镜像入口](../../../docs/stage-196-inspect.md)在首尾及实际改写处查 `value` 与 `sent`。仍不宣称片外 I/O、速度角、完整 RBF 或实板。

手动 Actions `validation=pir`。从根运行 `python3 -B -m experiments.stage194.targets.cv_bank target/release/xumi "$RUNNER_TEMP/hardware/cv-bank"`。与原三个窗口使用同一宿主环境，输出目录不得存在。CI 保存每次输入、命令、实际交付和首差。原件与故障均不在本机生成。
