# Cyclone V：同一 LAB 内两路匹配只改两个配置位

2027-01-01 · [原生调用](../experiments/stage194/targets/cv-logic/README.md) · [验收预期](../experiments/stage194/targets/cv-logic-plan.md) · [片内时钟选源](stage-194-cv.md) · [5CSEBA6U23I7 的数据边界](stage-194-targets.md#cyclone-v-se-5cseba6u23i7仅-fpga)

[双路匹配](../experiments/stage194/targets/cv-logic/split_match.xum)同时检查两份三位值，共用两位标签。第一路判断 `4 × first + tag == KEY`，第二路判断 `4 × second + tag != 11`。将 KEY 从 9 改为 25 时，第一张表让原地址不再命中，只在新地址命中。第二张表不变。

## 两个翻转位在哪

[Actions 53209900766](https://github.com/DreamZora/xumi/actions/runs/53209900766/job/164776094769)，Ubuntu 26.04、Rust 1.99.0，受测 [Xumi 0.1.0-alpha.1，55f4f0ce](https://github.com/DreamZora/xumi/tree/55f4f0ceef83afdee9f846e612527f83e136390a51d544a825937d58087975b0)。以下是[原始交付](../experiments/stage194/targets/cv-logic/evidence/53209900766/deliveries.tar.xz)中种子 1、低两位按 A/B 接入、命中表在上半时的十六进制字节。偏移从 0 计数。

| LAB.016.018 内位置 | 取消地址 9：CRAM 坐标、字节变化 | 开启地址 25：CRAM 坐标、字节变化 |
| --- | --- | --- |
| ALM 0 | (1509,1631)，偏移 10：`0b → 03` | (1519,1631)，偏移 20：`03 → 0b` |
| ALM 5 | (1509,1554)，偏移 40：`d0 → c0` | (1519,1554)，偏移 50：`c0 → d0` |

为什么一处变位是 3，另一处却是 4？按 [Mistral 665cb3c2 的列类型和起点](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L56-L77)及[行基址](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cyclonev.h#L1101-L1105)，X16Y18 的 LAB 从 (1499,1550) 起。[普通 LAB 的展开规则](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/tools/mux_to_source.py#L83-L116)将 ALM 0 的局部行 4 映到 1550 + 85 − 4，而 ALM 5 映到 1550 + 4。两个观察窗分别从 1628、1550 行开始，各列八位，低行在低位。

## 从实交字节还原两半

[数据描述](../experiments/stage194/targets/cv-logic/device.toml)按 [LAB 单元图](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/lab-cell.pdf)与[连接模式](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/lab-modes.pdf)给出两个独立出口。每半含一张 16 行和两张 8 行的表。A/B 是共用输入，上半另接 C/E0/F0，下半另接 D/E1/F1。两半同时要求 `ARITH_SEL=6`，分别写 `TMODE=0`、`BMODE=0`。

[独立读取器](../experiments/stage194/targets/cv_logic.py)直接查[上游掩码坐标和模式值](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/lab-mux.txt#L56-L69)，将每份 60 字节按坐标还原为 64 位真值和 11 位控制，枚举全部 256 种输入后再核对生产布局和网表。未用 ALM 与未投影位的零仅为空白。未添加板级焊球、虚构延迟或预制外围。

- [源级仿真和实际交付](../experiments/stage194/targets/cv-logic/evidence/53209900766/cv-window.json#L2291-L3596)：每版命中 8 行、拒绝 248 行，改参首差在第 9 行。原顶半为 `00000200`，换 KEY 得 `02000000`，底半保持 `fffff7ff`。只交换 A/B，顶半依次为 `00000400`、`04000000`。
- 分别改变 ALM 编号、共用输入次序和两个出口的分工，得到八组接线。每组两种 KEY、三个种子，直接声明和编制包分别交付，另加两份撤回，共 **98 份交付、16 种不同的字节内容**。同输入下两种入口的镜像、布局和网表逐字节相同。
- [逐位破坏](../experiments/stage194/targets/cv-logic/evidence/53209900766/cv-window.json#L3597-L4582)检出全部 64 个真值位和 11 个控制位。两表对同一选择位要求相反值时，[生产侧](../experiments/stage194/targets/cv-logic/evidence/53209900766/cv-window.json#L4583-L4588)定位到位 63。私有输入跨半错接、将单独一个输出换到另一个 ALM、强制 `balanced-2` 也被拒绝。撤回后重新得到原配置。

**查表地址不等于外部导体电平。** [nextpnr 对地址和结果反相的假设](https://github.com/YosysHQ/nextpnr/blob/77c7f3e418a1ebae2cb3f4b45a6f496a13a747b8/himbaechel/uarch/mistral/lab.cc#L860-L888)仍有待核实之处。这里从每个表的地址输入观察到原始表值，反转地址与反转结果分别在第 9、0 行被识别。不能据此确定经过 GOUT、寄存器或 GIN 后的电平，也不能推广到相邻的 MLAB；后者[首个掩码位](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/mlab-mux.txt#L72)已是 (7,6) 而非 (2,5)。
