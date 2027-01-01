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

## 跨区数据怎样与时钟选择分开核对

[独立的跨区例](../experiments/stage194/targets/cv-logic-link/README.md)从两个 GIN 的**输出**到两个 GOUT 的输出。这样可以核对片内互连，不需要先假定 ALM 的原始表值经 GIN 后是否反相。两组数据从相反方向越过两条水平时钟分支的边界：

| 方向 | 起点 | 水平线 | 瓦片分发 | 观察点 |
| --- | --- | --- | --- | --- |
| 向东 | x13 GIN 0 或 2 | x14 H3.0000 | x17 TD.0033 | x17 GOUT 3 或 5 |
| 向西 | x16 GIN 0 或 2 | x14 H3.0017 | x13 TD.0007 | x13 GOUT 2 或 4 |

这里的 x14 仅为两根 H3 的地址，不能用它确定方向。按[预登记路径](../experiments/stage194/targets/cv-logic-link-plan.md)，[读回端](../experiments/stage194/targets/cv_logic_link.py)同时检查 Mistral 的路径来源 `sx120f-r`、正向负载 `sx120f-l`、驱动 `sx120f-d`、可选反相项和驱动记录，最后按[模式表](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-rpats.cc)的实际槽号定位配置位。模式 16 是个容易误判的例子：[负载表的末位用于选择驱动器](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-rmux.cc#L1248-L1270)。即便它是 1，也不代表信号反相。

[水平钟分发](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/docs/cyclonev_details.rst#L28-L46)单独从两个 RCLK 输出开始。HCLK.000 对应 x13；HCLK.016 对应 x16 和 x17。此前的[扇区观察](stage-194-cv.md)止于 HCLK，三处反相使它和 RCLK 相反。从 HCLK 到 TCLK 还要通过 HCLKB、XCLKB1、XCLKB2A 和 TCLK 自身的驱动，后三段各反相一次。因此瓦片钟输出与起点同相。此处只验证路径的组合电平，没有请求动态切换时钟、时钟域交付或脉宽检查。

### 第一次拒绝的理由不对

[Actions 53211123878，修订 30349335](https://github.com/DreamZora/xumi/actions/runs/53211123878/job/164779988286) 交付了 96 组、每组两份，其中原始接线的字节为：

```text
82 08 c2 00   20 20 20   80 0a 12 14   00 06 00 00 08 20 00 00
扇区和水平钟   三个瓦片钟   两向 H3 和 TD   东西各两个 GOUT
```

首次运行停在[最后一项拒绝检查](../experiments/stage194/targets/cv-logic-link/evidence/53211123878/cv-window.json#L12758-L12763)。原先全部站点都绑定片内观察端点，没有独立逻辑站点，也未指定路由容量池。[资源计分](../src/fabric/pir/selection.rs)无法得出非零容量，[评分入口](../src/fabric/profile.rs)在检查时序场景前就判定没有可计分的目标。没有交付半包，但不符合要求的缺场景诊断，未执行撤回。[首次输入、命令与交付](../experiments/stage194/targets/cv-logic-link/evidence/53211123878/deliveries.tar.xz)保留。

### 计入 H3 后，资源不足与缺时序角可以区分

[Actions 53212493000](https://github.com/DreamZora/xumi/actions/runs/53212493000/job/164784388866) 用 [修订 d77b7cb6](https://github.com/DreamZora/xumi/tree/d77b7cb6eef13e336dd638ba0229fc3e02030efbf0c9404394986bb60395f563) 和同样的工具版本复跑。器件声明按实际占用的 H3 入口各记一份，容量是观察窗中两根不同导体，不是整片上限。

- [资源和时序反例](../experiments/stage194/targets/cv-logic-link/evidence/53212493000/cv-window.json#L12821-L12828)：只给一条容量时，第二条线被拒绝。去掉整个池，恢复原来的空任务拒绝。恢复两条容量并指定 `timing-3`，唯一布通的候选确实占用两条 H3，但缺早晚场景，未评分、无胜者。原示例共选 25 个开关，全部时延未知，5 条路径均未签核。
- [首个错接](../experiments/stage194/targets/cv-logic-link/evidence/53212493000/cv-window.json#L4590-L4632)：TD.017.018.0033 改用码 128，走本地 GIN.016.018.0002，不再经过 H3。这个码在原始表中合法，仍被读回端定位并拒绝。另检出[138 个 CRAM 位](../experiments/stage194/targets/cv-logic-link/evidence/53212493000/cv-window.json#L11907-L12820)与 14 个填充位逐位破坏、错换真实来源与截断。
- [本轮交付](../experiments/stage194/targets/cv-logic-link/evidence/53212493000/cv-window.json#L5788-L11906)共 **32 种接线 × 3 个种子 × 两种入口，另加两份撤回，共 194 份**。每份各验 16 种电平，恢复五条路径。两条数据各三跳；三条时钟各八跳，其中两条共享前五跳，实际不同开关为 `2 × 3 + 3 × 8 − 5 = 25`。交换水平钟来源后，前四字节变为 `82 18 40 10`，其余不变。恢复后得到原稿字节。[本轮原件](../experiments/stage194/targets/cv-logic-link/evidence/53212493000/deliveries.tar.xz)保留隔离进程的命令、输入和输出。

两类观察窗分别验证了配置位、内部互连与时钟分支，不能串接成已验证的整片通路。仍缺可独立核实的表外极性、封装信号与使能、完整时序模型、全片未用资源及 RBF 编解码。第 194 阶段对该料号的[完整迁移合同](roadmap.md#从算法改进到厂家对照)尚未满足。
