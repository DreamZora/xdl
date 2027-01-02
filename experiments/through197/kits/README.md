# 两套解包程序的物理实现复验

## 预登记 · 2027-01-01

实现起点 `f2976c1e`，本组入口起点 `066a4f58`。按[双构建合同](../../../docs/roadmap.md#每阶段如何保住正确性取舍与性能)在一台 GitHub Actions 运行器上用当前修订的普通版和静态 ORC 版分别交付。两份程序都从[各自验收包](../../stage136delivery/README.md)中解压。技能脚本在宿主机按解释器、ORC 两组核对；物理生产单独隔离，不挂载仓库、宿主脚本或外部 EDA。构建类型不改变硬件，只有技能仿真指定执行引擎。

| 公开输入 | 必须观察到的结果与反例 |
| --- | --- |
| [一字节声明](../../stage184/description/README.md)与[制包交接](../../stage184/pack/README.md) | 两种程序都能检查并编制；包内 6 根线、4 站、3 边、8 位，接收者只拿到对方的编制包。两种入口镜像异或、与、撤回异或为 `6e → 1e → 6e`；四行分别恢复。独立修改拼写、已编制图的一处索引、封装均须在发布前拒绝，恢复后同字节交付。非对称真值仅倒换表地址应由 `4e` 变为 `2e`。 |
| [时钟样例](../../stage189/README.md#单字节联合判据) | 镜像 `0f` 的每个使能位均影响行为。两角共十二个端点裕量与预登记逐项一致。只改倍频和输出分频令 VCO 降至 500 MHz；另删快角保持弧。前者即使未选档也拒绝，后者显式选档拒绝。恢复后原镜像与时序不变。 |
| [九档](../../stage185/hardware/README.md)和[帧](../../stage191/README.md) | 原 59 项与三个坏镜像，两种构建实际交付一致。按同一独立读回规则检查未用组员、101 字帧、地址、纠错、填充、校验与恢复；不得按输出长度单独签收。 |
| [四包 48 份](../../../docs/stage-186-bench.md) | **每套**从本次真实镜像恢复：iCE40 三款各 2 设计 × 3 种子，GateMate 2 设计 × 3 种子，另两族审计电路各 4 稿 × 3 种子。复用[原生回读](../../../.github/targets/README.md#下载和复核原生数据)与[审计稿](../../stage183/physical/native-plan.md)的独立解码、故障、恢复与图检查。两构建逐份核对镜像、布局、电路及报告。 |

[上游反例](../../../docs/studies/pir-regressions.md)中的声明漏用、索引错配、条件下降弧屏蔽上升沿、存储写沿及整帧省略，沿用上述公开判据。独立解码先取镜像与测试引脚，后对账生产图。错误、缺项、未测和恢复分列。公开回归不代替新保留题、真实器件完整时序签核、厂商速度或上板；两族实板均为 `not_run`。

## 在 Actions 运行

从已审阅的分支手动调用 [CI](../../../.github/workflows/ci.yml)，选择 `validation=physical-kits`。只在一次性的 Ubuntu 26.04 x86-64 运行器上执行。[配对作业](../../../.github/workflows/systems.yml)先解包并核对两套程序与库根。用本修订的技能脚本分别检查八组工程，再执行：

```sh
python3 -B -m experiments.through197.kits.models "$XUMI" "$JIT" "$OUT/physical/models"
python3 -B -m experiments.through197.kits.features "$XUMI" "$JIT" "$OUT/physical/features"
bash experiments/through197/kits/images.sh ice40
bash experiments/through197/kits/images.sh gatemate
```

`XUMI`、`JIT` 是两套解包程序，`OUT` 是该次运行新建的证据目录，`physical` 为其中的新目录。两族分别制备[固定版本数据和独立工具](../../../.github/targets/README.md)，每个生产进程只装入本题所用的显式数据与输入。技能中的 HX1K 分频灯另做隔离生产，不计入 48 份。

下载 `paired-physical-kits-<运行次数>`，从 `revision.txt` 和两份 `kit-*.json` 确认实际程序。查看 `physical/` 下的结果：

- `models/{default,static-orc}/report.json`：按**接收者**记录交接镜像、必拒诊断、时钟和九档判定、帧故障。该组以两份报告和成功交付件一致为最终检查。
- `features/*.json`：下列九组、[异宽存储](#异宽存储)、[互斥读写](#互斥读写)、[四路乘积](../../stage190/products/quad/README.md)（`truncated.json`）、[独立使能](../../stage197/tdinit/README.md#独立片选和写条件的同机对照)（`enabled.json`）、[未知上电](../../stage190/storage/power-up.md)（`power_up.json`）、[分散初始位](../../stage191/initialization/axes.md)（`frame_axes.json`）、[物理比较](../../stage195/compare/README.md)（`comparison.json`）、[同线换位](../../stage188/site-order/README.md)（`placement.json`）、[上升沿与下降沿](../../stage189/edges/README.md)（`edges.json`）及[独立使能和复位脚](../../stage190/reset/controls/README.md)（`register_controls.json`）分别保留两套工具的镜像字节、时序、复用范围或拒绝原因。失败时记录对应异常并继续独立项，最终有失败或两套结果不同均返回非零。
- `{ice40,gatemate}/paired.json`：各 30、18 份每套。先用[既有配对入口](../../through183/images.py)核对审计稿的旧回执，再用本次的每份镜像重新解码和回放。首次错配在第 5 拍检出。独立观测与生产图对账分列。
- 两族各自的 `{default,static-orc}/evidence/`：`native/多级路径` 下有交付和故障摘要，`timing.json` 保留旧包缺弧与未签核项。单项失败看对应步骤的首个异常与已上传材料；缺报告不能按通过处理。

## 匿名固定门与可编程表同时改号

第 29 组 `features/fixed_cut_edits.json` 复查[三脚分频器](../../stage190/reset/output_shadow/README.md)。在同一会话依次选 KEY 为 3、0、4、3。4 必须拒绝且不留交付目录。成功改稿及用首稿检查点另起进程改为 0，均须复用 56 个站点、只改两位表参数；布局、接线、时序和字节必须分别与干净交付相同。

## 输出垫已经计入发射时间

第 28 组 `features/egress.json` 从[同一导体的寄存器输出](../../../docs/stage-189-egress.md)复查双角 12 项，要求直连镜像为 `0b`。换回开关后不能借用整体测量，删除外部窗口仍报缺项；撤回后编制包必须给出相同的完整结果。

## 同沿输出副本

第 27 组 `features/output_shadow.json` 从[三脚分频器](../../stage190/reset/output_shadow/README.md)核对原反馈、输出副本和唯一可写表。四种终值依次交付 `08 00`、`01 00`、`04 00`、`02 00`，撤回到 `08 00`。移除反相器或独占输出位置时必须拒绝。

## 两个状态共用一根使能信号

第 26 组 `features/mixed_controls.json` 核对[只有一个使能脚的器件](../../stage190/reset/mixed/README.md)。每个版本都要从镜像恢复两只寄存器的独立更新。面积三档选 `d6`，均衡和时序六档选 `e6`；检查两个角的 40 项时序、误接使能和复位后恢复。

## 低位和与进位入口分开布线

第 25 组 `features/adder_entry.json` 验证[两支路加一](../../stage187/adder_entry/README.md)。三位输入的最低位同时走向反相表和高两位加法段的进位入口。九档、源码包与编制包均须发出 `1d`，从镜像独立算得 1 到 8，并在两个角核对 16 条建立和保持检查。断开或反接任一支路必须拒绝。将反相表的行顺序倒置会交付 `1e`，但首个输入 0 的结果已错，恢复后重验。

## 固定门之间的一张表

第 24 组 `features/scarce.json` 只给[七位置比较器](../../stage187/logic/scarce/README.md)的四位窗口提供可编程表。KEY 依次为 3、0、2、1、4、3，检查六份两字节镜像、四根实际输入和首尾交付。故意接错消费端，须拒绝；恢复原线后再查原稿。独立比较器允许 4。另在 `combined` 中检查[完整反馈](../../stage187/logic/scarce/feedback/README.md)，同一个判断必须驱动十路清零及两份灯状态。该实现缺少位 12 的清零线，故 KEY=4 应在展开时被拒绝。

[Actions 53275669010](https://github.com/DreamZora/xumi/actions/runs/53275669010/job/164986398118) 使用 `59d5807e`。两套程序均选用 `exact-cut-2`，[六次交付](evidence/53275669010/physical/features/scarce.json)分别为 `08 00`、`01 00`、`04 00`、`02 00`、`10 00` 和 `08 00`。错接返回 `E_IMPLEMENT`，撤回恢复。[24 组功能](evidence/53275669010/physical.tar.xz)一致，每套另通过八组技能示例及 30 份 iCE40、18 份 GateMate 无板回放。该程序的完整反馈问题保留在[同机对照](../../stage187/logic/scarce.md#别让其他支路提供的固定门打乱当前子树)。

### 一次判断同时驱动 12 个接收端

[Actions 53279065400](https://github.com/DreamZora/xumi/actions/runs/53279065400/job/164997357842) 的 [`0a6ad84c`](evidence/53279065400/revision.txt) 与[同机对照 `d1bfd340`](../../../docs/stage-194-eg4-carry.md#同一个编制包能否修改闪烁间隔)使用相同的编译器源码。这次在第 24 组内增加完整反馈，两套程序的 [`combined` 五次交付](evidence/53279065400/physical/features/scarce.json)均选 `adder-0-exact-direct-cut-2-control-pins`。对 `KEY=3、0、2、1、3`，镜像依次为 `08 00`、`01 00`、`04 00`、`02 00`、`08 00`。每稿从 79 个站点的实际接线核实，十路清零门、片内灯异或门和输出寄存器的使能都接同一条终值网。

独立比较器在 `KEY=4` 交付 `10 00`，错接时报告 `E_IMPLEMENT`，撤回恢复原件。完整反馈则由工程约束拒绝 `KEY=4`（`E_CONSTRAINT`）。这里的两字节只记录合成夹具中唯一可编程表的 16 行。

[24 组结果](evidence/53279065400/physical.tar.xz)逐组一致。每套另有 [30 份 iCE40](evidence/53279065400/physical/ice40/paired.json) 和 [18 份 GateMate](evidence/53279065400/physical/gatemate/paired.json) 通过无板回放，时序未签核。[普通版](evidence/53279065400/skill-default.log)和[静态 ORC](evidence/53279065400/skill-static-orc.log)各通过八组技能示例；[152 次](evidence/53279065400/exec-default.jsonl.xz)与 [167 次](evidence/53279065400/exec-static-orc.jsonl.xz)隔离调用的启动链均完整。

## 两段加法和出口

第 23 组 `features/adders.json` 分开核对[完整进位、回绕和加一](../../stage187/adder/README.md)。从 77、27 和 7b 三份镜像还原段间接线和末端开关，逐项检查 2,080 组输入。校验通过但初始进位写错的交付必须在输入全零时被独立读回拒绝。

### 加法和配置帧复验 · 53271307621

[Actions 53271307621](https://github.com/DreamZora/xumi/actions/runs/53271307621/job/164972353487) · [受测修订 `10315696`](evidence/53271307621/revision.txt) · 2027-01-02 UTC。普通版与静态 ORC 版的 [23 组结果](evidence/53271307621/physical.tar.xz)逐组相同。[加法回放](evidence/53271307621/physical/features/adders.json)中每套的 `77`、`27`、`7b` 分别通过 1,024、1,024、32 组输入。禁用段间或末端开关均使完整和无法交付；仅禁用末端开关仍可交付回绕结果。初始进位错写为 1 时，首差为 `full_sum(0,0): 1 != 0`，撤回后恢复 `77`。

第 191 阶段的两份报告（[普通](evidence/53271307621/physical/models/default/report.json)、[静态 ORC](evidence/53271307621/physical/models/static-orc/report.json)）还核对了两种容易漏掉的配置：

- `frames.group_resources`：九档都能触发[不可放置的控制行](../../stage191/group-resources.md)。激活时位 7、8 实发 0、1，切至另一组后位 7 回到默认值 1。错误的资源名被拒绝，恢复后原字节一致。
- `frames.modbus`：在[普通帧示例](../../../docs/stage-191-modbus.md)前另加 `123456789` 和校验 `37 4b`，共 5 帧、218 字节。两段固定命令分别得到 `5d 01`、`60 44`。四份坏镜像均被拒绝，改载荷再撤回得到原文件。

两套程序分别通过[解释器技能](evidence/53271307621/skill-default.log)和[静态 ORC 技能](evidence/53271307621/skill-static-orc.log)的八组示例；[启动记录](../../stage136delivery/README.md#逐次追踪复验--53271307621)保留每次调用。每套另有 [30 份 iCE40](evidence/53271307621/physical/ice40/paired.json) 和 [18 份 GateMate](evidence/53271307621/physical/gatemate/paired.json) 镜像通过无板回放。两套的电路、布局、镜像和报告逐份相同，时序未签核。

## 工程禁用具名开关

查看 `physical/features/disabled.json`。按[禁用与恢复判据](../../stage188/disabled.md)，在[一字节异或电路](../../stage184/description/README.md)上固定一张图：`east → south` 有两条同向平行边，配置地址 4、7 分别开启 `a`、`bypass`。另有 `west → tap` 旁支 `watch`，地址 4 为零时导通。位序为高位先发，地址 0～3 是异或四行，5、6 是另一输入和输出。

| `--pins` 顶层的 `disabled_switches` | 独立预期 |
| --- | --- |
| 省略、空列表、最后撤回 | `6e`，原边序号 0，撤回后完整交付件与原稿一致 |
| `["a"]` | 源包和编制包均为 `67`，原边序号 1，显式整网和支路求解也应如此 |
| `["watch","bypass"]` | `6e`，交付和 `device inspect --report` 按名称排序列出两项 |
| `["a","bypass"]` | 同一输入的两条路都断，不能发布 |
| `["a","watch"]` | 布局不经过旁支，但 `67` 会让它导通，不能发布 |

在实际 `67` 交付报告中追加禁用 `watch`，保留镜像、布局和电路不动，`device diff` 也应拒绝。恢复报告后，比较原稿与改线稿应只有一个字节不同，站点未改，移除 `a` 并加入 `bypass`。

**实测** · [PIR 53263409507](https://github.com/DreamZora/xumi/actions/runs/53263409507) 与[两套解包程序 53263413785](https://github.com/DreamZora/xumi/actions/runs/53263413785) 同为 `11df2ab2`。两套均[从 6e 换为 67 再撤回](evidence/53263413785/physical/features/disabled.json)，篡改禁用要求在 `device diff` 定位到 `watch` 实际导通。22 组检查、每套 [30 个 iCE40](evidence/53263413785/physical/ice40/paired.json) 与 [18 个 GateMate](evidence/53263413785/physical/gatemate/paired.json) 镜像的无板回放、[普通](evidence/53263413785/skill-default.log)和[静态 ORC](evidence/53263413785/skill-static-orc.log) 的技能复验通过。[原件](evidence/53263413785/physical.tar.xz)不含厂商工具或 EG4 私有资料。

## 追加预登记：从实际解包程序验证后续能力

基于 `d6a99eff`，在相同的 `physical-kits` 作业内从空目录分别运行普通版和静态 ORC 版。沿用[上游故障清单](../../../docs/studies/pir-regressions.md)中声明漏用、共享字段错配、缺弧误选与旧路径误用的判据。用下列公开夹具的手算字节和故障点验收实际交付，原有 Rust 测试仍负责完整输入穷举、逐沿行为与细粒度故障检查。

| 受测能力 | 实际交付、单点拒绝与恢复预期 |
| --- | --- |
| [双出口](../../stage187/fracture/README.md) | 两路共表的六位奇偶校验、分表的五位校验与全与，两个出口必须同时接通。末字节分别为 `c0`、`d0`；第二口单独把 b 改 i 要九根不同的线，不能塞入八根。还原后逐字节相同。 |
| [限定 PFB 与保持单口](../../stage188/eg4/README.md) | M0+M1 被单口存储占用，写控制占 L0，六输入函数仅能到 L1；原 26 字节末尾 `ff 3e`，使能表为 `d0`，初值和真值必须完整。仅让 L1 出口清位 194 应因共位反写拒绝；恢复后重建。本项并非实片 EG4 数据。 |
| [异步控制](../../stage190/reset/oracle.md)与[内部乘加](../../stage190/products/README.md) | 两级释放接法只能是 `e5` 或 `da`，改复位值次字节 `56 → 76 → 56`。改极性不能降级成同步复位。硬乘有反馈 `7f`、无反馈 `5f`；反馈裕量 2990 ps，把最小周期从 7000 改为 9991 ps 必须拒绝，恢复后时间及字节不变。 |
| [双银行](../../stage190/storage/README.md)与[硬绑定](../../stage190/interfaces/oracle.md) | 旧值普通、快速、同址前递分别为 `95 3c 06`、`95 3c 0e`、`95 3c 07`，56 项检查不能因少一条掩码保持弧而减少。接口依次核对应用、串行、存储、信用及共用模式；另占串行差分负脚 N 必须拒绝，撤回后恢复 `45 0a`。 |
| [求解器](../../../.agents/skills/xumi/references/routing.md)和[增量](../../stage193/README.md#常驻进程内的时序与帧复用联合预登记) | 种子 7，整网和支路都输出 `6e`，相同支路输入的一、二线程布局相同；整网指定线程数应拒绝。会话保留两帧及所有路径，加空行只换源码身份，改与门只换首帧，输出冲突后撤回仍只改首帧；每步对照独立进程。截断检查点后拒绝，再从完整检查点重算时序与帧，不可用缓存代替复查。 |
| [定位和解释](../../../docs/stage-196-inspect.md) | 站点 cell 的第一脚 low 接 south，位 1 属参数 1，开关 a 延时 7 ps。越界位 8 拒绝，换回位 1 恢复。只给交付报告，1000 ps、面积三级的首选与次选分别占 15、17；伪造胜者拒绝。只给 339 ps 错误日志，最小违例见证为 −1 ps，不能算有胜者。 |

每组必须在各自的隔离生产过程中通过；故障不得留下半包。与原验收不同的结果保留原始输入及首差，不改旧判据。此组不做任何厂商工具、实板或性能判胜。

## 从目的线反查相容开关

在 [`inspect` 组](features.py)查看 `physical/features/inspect.json` 的 `wires`。按[一字节判据](../../stage196/inspect/wire.md)，`south` 的三条入边中，`6e` 同时符合来自 east 的两条平行边，`66` 没有相容边，`67` 仅符合 west 的开关。`6f` 同时符合原 east 和 west 两条边；反相平行边在位 4 匹配，但位 7 要求零，实际发送一。同源、反相和首个冲突均须保留，不能从相容性推定实际占用。

用 `--wire south` 与 `--wire-id 2` 混查，重复项应相同。另核对反向无条件边、无入边及未提供镜像的结果。未知名称、编号越界和截断镜像应整次拒绝；只给编制包和原始 `6e` 后恢复全部查询结果。

## 异宽存储

在 [`13def4f3` 的公开题](../../stage190/storage/asymmetric/README.md)上追加 `features/asymmetric.json`。
两套程序分别用 `area-3` 交付。只改读宽为 8 或只让写使能更新窄字选择位时必须拒绝；恢复后重建，
1,153 字节逐字节不变。合成时序覆盖 57 个输入与 9 个输出的建立和保持、两个时钟脚的高低脉宽，
共 136 项；输出建立余量均为 280 ps。

从镜像末字节确认唯一模式已启用（`01`），从前 1,152 字节按位址 `9 × rd` 读、`18 × wr` 写。
先倒序读完全部 1,024 个窄字，再在末行跨分量写入（数据 `0x200`，掩码 `0x300`）。
同沿读高分量得旧值 `0xd2`，后两次读低、高分量得 `0x49`、`0xd3`。
停读并写入整行 `0x20000`，输出保持 `0xd3`；零掩码写全一时读高分量仍为 `0x100`，再读低分量为零。
另在隔离目录用 `xumi split.xum --image DATA=rows.hex --events -` 对照同一预期。
无复位，初始输出未知；每拍依次给低、高电平，解释器须核对全部 2,060 个事件。
这些判据只适用于本题的合成器件。

## 互斥读写

[`8da3ea36` 的公开题](../../stage190/storage/noncolliding/README.md)使用同沿同址碰撞时读值无保证的合成器件。
两套程序分别对 `read_old`、`read_new` 选 `area-3`。把写使能 `!re` 改为 `re` 时，
两种写法都必须报 `cannot exclude same-word collision`，且不留下交付目录。
恢复后均应交付 `a9 74 01`。从实际镜像读完 8 个窄字，再对末行做掩码写、零掩码写和回读，
按公开题核对 14 拍输出。结果见 `features/noncolliding.json`。

核对电路时，除 17 个 I/O 外应只有一个存储块。高有效 RE 和低有效 WE 共接 `re`，
各自都须有建立和保持检查。含其余输入、两个输出、两个时钟脚的高低脉宽，共 38 项；
两个输出的建立余量均为 280 ps。

## 首次两套程序复验 · 53177619689

[Actions 53177619689](https://github.com/DreamZora/xumi/actions/runs/53177619689/job/164673773418) 使用 [d6a99eff](evidence/53177619689/revision.txt) 的 [普通版](evidence/53177619689/kit-default.json)与[静态 ORC 版](evidence/53177619689/kit-static-orc.json)。**两套各从 48 份实际镜像恢复行为。** 同一题、同一种子的镜像、网表、布局和报告逐字节相同。两套合计 96 次回放、68,946 个引脚观测时刻，未计定向故障、重复恢复和技能分频灯。追加的 `features` 组不在此修订，单列验收。

| 每套输入 | 镜像份数 | 引脚观测时刻 | 首差与恢复 |
| --- | ---: | ---: | --- |
| [三款 iCE40](evidence/53177619689/physical/ice40/default/evidence/native/summary.json) | 18 | 3 × (3 × 95 + 3079 + 1043 + 2399) = 20,418 | 反沿 RAM 写入、掩码、初始化和乘法模式独立检查；HX1K 每种子接受后复位 736 次仍落地 |
| GateMate [计数器](evidence/53177619689/physical/gatemate/default/evidence/native/pulse_count/summary.json)与[掩码存储](evidence/53177619689/physical/gatemate/default/evidence/native/masked_bank/summary.json) | 6 | 3 × (24 + 4125) = 12,447 | 首个存储字错误在地址 0、交换写掩码在周期 2050 检出；恢复后重新交付原镜像 |
| 审计叶 [HX8K](evidence/53177619689/physical/ice40/paired.json) 与 [CCGM1A1](evidence/53177619689/physical/gatemate/paired.json) | 24 | 2 × 4 × 3 × 67 = 1,608 | 每种子、每目标用错增量或错引脚预期均在第 5 拍暴露；原稿、换脚、撤回结束值为 2，改逻辑为 6 |

- [普通版接收](evidence/53177619689/physical/models/default/report.json)与[静态版接收](evidence/53177619689/physical/models/static-orc/report.json)都重建出 `6e → 1e → 6e` 和 `4e → 2e`。两角十二项裕量与单字节预期一致，九档 59 项及三个坏镜像符合判据；2,847 字节帧另检出六种镜像损坏与四种设备声明错误。
- [解释器](evidence/53177619689/skill-default.log)和 [ORC](evidence/53177619689/skill-static-orc.log)均通过技能八组示例。另查 HX1K 50 MHz → 2 Hz 分频灯为 25 个触发器、56 个 LUT，镜像 32,216 字节。[交付原件](evidence/53177619689/native.tar.gz)保留上述 96 套及两份分频灯的镜像、电路、布局与报告，不含工具或器件数据库。
- [iCE40 时序](evidence/53177619689/physical/ice40/default/evidence/timing.json)与[GateMate 时序](evidence/53177619689/physical/gatemate/default/evidence/timing.json)仍为 `not_verified`。例如 GateMate 计数器种子 1 的四条同钟路径可估算，另八条路径缺少时延。无板复验不推断上电与电气行为。

## 追加九组能力与四包联验 · 53182318353

[Actions 53182318353](https://github.com/DreamZora/xumi/actions/runs/53182318353/job/164688647813) 在 [`a5842d9f`](evidence/53182318353/revision.txt) 验收了[冻结版](../../../docs/stage-196-freeze.md)的程序和技能。普通与静态 ORC 解包后，九组实际交付、拒绝与恢复全部一致。每套另从 [iCE40 的 30 份](evidence/53182318353/physical/ice40/paired.json)和 [GateMate 的 18 份](evidence/53182318353/physical/gatemate/paired.json)实际镜像恢复电路。两份技能记录分别为[解释器](evidence/53182318353/skill-default.log)、[静态版](evidence/53182318353/skill-static-orc.log)。

- [共表与分表](evidence/53182318353/physical/features/fracture.json)末字节为 `c0` 与 `d0`；[PFB](evidence/53182318353/physical/features/pfb.json)镜像末尾为 `ff 3e`，同址可能冲突的写法被拒。
- [异步复位](evidence/53182318353/physical/features/reset.json)的 `e556 → e576 → e556`、[乘加反馈](evidence/53182318353/physical/features/feedback.json)的 `5f → 7f` 和 2990 ps 裕量、[双银行](evidence/53182318353/physical/features/banks.json)的 56 项检查及[五种接口绑定](evidence/53182318353/physical/features/interfaces.json)均符合登记值。
- [整网与支路](evidence/53182318353/physical/features/routing.json)都交付 `6e`；[连续改稿](evidence/53182318353/physical/features/edits.json)在输出冲突后仍能回到 `6e80`；[报告查询](evidence/53182318353/physical/features/inspect.json)检出越界配置位和伪造胜者。
- [完整物理附件](evidence/53182318353/physical.tar.xz)含两套程序交接记录、镜像、实测路径和反例。本次尚未支持单侧延迟声明；该能力须在新修订另验。

## 审计工程的换档拒绝与撤回

原来的[审计工程](../../stage183/physical/native-plan.md)覆盖改步长、换接脚、撤回，但没有在同一份已改脚工程上换档。[第一批合同](../../../docs/roadmap.md#第一批并行交付)要求单独验证。以 `a11470cf` 的 `physical-kits` 为基线，原四稿和固定回执不变；追加以下检查，不增加 48 份回放的分母：

1. 在 HX8K 和 CCGM1A1 上，两种解包程序各自取种子 1 的 `repin` 输入。旧包没有早晚场景；逐一指定三方向、三级偏好，必须以 `no eligible candidate` 拒绝，每次报告实际请求的档位、无胜者、无可数值排序的最小违例见证和缺场景原因。不得退回未选档模式、取消原约束或留下半份交付。
2. 撤回 `--opt`，其余输入不动，向同一目录交付。四个文件必须与刚才独立读回的换脚稿逐字节相同。这样能区分旧工程被错误地强制选档和必要的拒绝。全量换回原脚后的恢复仍由原来的 `restored` 验收。

## 单侧延迟与两套交付 · 53189897422

[Actions 53189897422](https://github.com/DreamZora/xumi/actions/runs/53189897422/job/164712613568) 在 [a11470cf](evidence/53189897422/revision.txt) 运行。当慢角入口只声明 `{max = 17}` 时，[普通版](evidence/53189897422/physical/models/default/report.json)与[静态 ORC 版](evidence/53189897422/physical/models/static-orc/report.json)在 12 项中均只缺 `sampled.hold`。建立余量仍为 9869 ps；不能把 17 ps 同时当作最小延迟。选档拒绝，恢复原始双界后保持余量为 38 ps，镜像回到 `0f`。直接读声明与编制包交接的结果一致。

每套另通过九组实际交付，独立读回 [iCE40 30 份](evidence/53189897422/physical/ice40/paired.json)和 [GateMate 18 份](evidence/53189897422/physical/gatemate/paired.json)。[两套原件](evidence/53189897422/physical.tar.xz)与技能的[解释器](evidence/53189897422/skill-default.log)、[静态 ORC](evidence/53189897422/skill-static-orc.log)结果分别留存。受测修订还没有上述换脚后换档的新增检查。

## 换脚后换档、窄读和传输块 · 53194172077

[Actions 53194172077](https://github.com/DreamZora/xumi/actions/runs/53194172077/job/164726201715) 在 [`133e66d2`](evidence/53194172077/revision.txt) 的普通版和静态 ORC 版均通过。每套对四包各自的 48 份镜像重复独立读回。下面的新增验证不扩张原分母：

- [HX8K](evidence/53194172077/physical/ice40/paired.json) 与 [CCGM1A1](evidence/53194172077/physical/gatemate/paired.json) 的 `repin` 稿各自逐档报告无早晚场景，没有胜者和最小违例见证；撤回后电路、布局、镜像和报告逐字节恢复。两器件、两构建共 36 次预期拒绝、4 次恢复。
- [异宽分量选择](evidence/53194172077/physical/features/asymmetric.json)每套一块 512 × 18 写、1024 × 9 读，镜像恢复、2,060 次显式事件和 136 项合成时序检查符合预期。最后六个样本是 210、73、211、211、256、0；错误几何与不同步选择分别被拒。
- 1,260 字节[分块传输](../../../docs/stage-191.md)在[两套程序](evidence/53194172077/physical.tar.xz)中分别检出 8 种坏镜像和 3 种错误声明。此前的 2,847 字节九档帧仍逐项核对。另见[普通版](evidence/53194172077/physical/models/default/report.json)、[静态版](evidence/53194172077/physical/models/static-orc/report.json)及[两套](evidence/53194172077/skill-default.log)[技能记录](evidence/53194172077/skill-static-orc.log)。

## 后分频、冲突与 9 Kbit 初值 · 53198285670

[Actions 53198285670](https://github.com/DreamZora/xumi/actions/runs/53198285670/job/164739294775) 在 [`9a40c5cf`](evidence/53198285670/revision.txt) 通过。已包含新的装载器与紧凑寻路记录。两套程序各自从 [30 份 iCE40](evidence/53198285670/physical/ice40/paired.json)和 [18 份 GateMate](evidence/53198285670/physical/gatemate/paired.json) 镜像恢复行为。两族均无板，未签核时序。

- [普通版](evidence/53198285670/physical/models/default/report.json)与[静态 ORC 版](evidence/53198285670/physical/models/static-orc/report.json)交接后，100 MHz 输入和输出、4 GHz 振荡和 2 GHz 后分频均符合模型。拒绝 5 组坏声明或派生数据；恢复镜像 `0f` 和 12 项检查。另从原生单口存储报文恢复全部 9,216 个初值位标签，见[TD 同机字节对照](../../../docs/stage-197-init.md)。
- [互斥访问](evidence/53198285670/physical/features/noncolliding.json)按读旧、读新分别拒绝可能碰撞的两口，恢复后均为 `a9 74 01`。38 项完整检查中，RE、WE 各有独立的建立与保持。双套件的[原件](evidence/53198285670/physical.tar.xz)、[解释器](evidence/53198285670/skill-default.log)与[静态版技能结果](evidence/53198285670/skill-static-orc.log)分开收录。

## 瓦片、四路乘积与选档缓存 · 53204444063

[Actions 53204444063](https://github.com/DreamZora/xumi/actions/runs/53204444063/job/164758789218) 以 [`7babd6ec`](evidence/53204444063/revision.txt) 核对 12 组特性，另有[两份解包程序的交付原件](evidence/53204444063/physical.tar.xz)。此前 [`1385929f`](https://github.com/DreamZora/xumi/actions/runs/53202117343) 的隔离回放不含四路乘积与缓存未命中时的单次生成改动。

- [普通版](evidence/53204444063/physical/models/default/report.json)与[静态 ORC](evidence/53204444063/physical/models/static-orc/report.json) 的两份瓦片从 `6f 1f` 改为 `6f 7f` 再复原。缺少东侧端口定位到第 21 行；让两侧反写同址时，配置位 1 冲突。可从东侧单元查回模板第 29 行及基址 8。
- [四路乘积](evidence/53204444063/physical/features/truncated.json)：共享符号下两份镜像为 `1f`、`0f`，分别恢复 `0x101e806`、`0xf41e11806`；只有一条支路换符号时因位 4 冲突拒绝。[选档改稿](evidence/53204444063/physical/features/edits.json)中只改行号、收紧周期被拒、再撤回，成功稿始终是 `00 4e 4d`，两次复用时序和传输帧。[选档解释](evidence/53204444063/physical/features/inspect.json)另查非法胜者和缺口。
- 每套分别核对 [iCE40 的 30 份](evidence/53204444063/physical/ice40/paired.json)和 [GateMate 的 18 份](evidence/53204444063/physical/gatemate/paired.json)镜像，报告、布局、电路及镜像一致。未签核时序。技能[默认](evidence/53204444063/skill-default.log)与[静态](evidence/53204444063/skill-static-orc.log)均通过。同线换位在此修订之后加入。

## 首次未知上电故障注入 · 53208036695

[Actions 53208036695](https://github.com/DreamZora/xumi/actions/runs/53208036695/job/164770204903) 运行 [`25e8675e`](evidence/53208036695/revision.txt)。两套程序均在[故障注入](evidence/53208036695/physical/features/power_up.json)遇到 `ValueError: 15`。仅按位翻转快速读旧模式 `0e` 的最低位会得到 `0f`，器件没有快速读新模式，故不能把它当成另一个有效交付。仍严格要求合法字节和每档手算值；独立重放在解码后反转读值选择，必须在第一次同址操作检出。原轮未完成三种读写方式的核对。

[同线换位](evidence/53208036695/physical/features/placement.json)已通过。两映射各保留四次路由调用；有可行树的映射另试八次同线位置，面积三级、均衡二级和时序三级分别选中 8、0、4。独立的 [30 份 iCE40](evidence/53208036695/physical/ice40/paired.json)和 [18 份 GateMate](evidence/53208036695/physical/gatemate/paired.json)每套均通过无板回放。[完整原件](evidence/53208036695/physical.tar.xz)保留失败和同时执行的成功项。

## 片选、上电、跨帧与同线换位复验 · 53211732075

[Actions 53211732075](https://github.com/DreamZora/xumi/actions/runs/53211732075/job/164781902640) 在 [`304b2493`](evidence/53211732075/revision.txt) 用普通程序和静态 ORC 程序分别交付，16 组特性全部通过。新增的目录对比命令不在这个修订内。

- [未知上电](evidence/53211732075/physical/features/power_up.json)的三种控制字依次是 `06`、`0e`、`07`，显式全零仍是 `00 00 06`。前两种读旧在第一次局部写后 `known=0`，第二次取到上次结果 `known=10, value=2`；读新第一次就是后者，第二次得到全知的 7。错误的同址读选择在第一拍检出，仍不接受非法 `0f`。
- [独立使能](evidence/53211732075/physical/features/enabled.json)只使用 48 个端口位和一个 RAM，16 个电平事件均符合预期。片选无效的写没有改变末字；有效写保持上次读数，再读才变成 3。另见[TD 原件对照](../../../docs/stage-197-init.md#把片选与写方向分开后仍按同一组字节交付)。
- [四轴映射](evidence/53211732075/physical/features/frame_axes.json)将 146,347 字节的初值字段缩至 154 字节，编制后的 18,432 个位置均相同。交换组内最后两个偏移导致 4,096 处错位，首错为逻辑位 7。两种声明互相独立交付，镜像一致。只改最后一位，变化的三个字节是 63,496、63,630、63,631。
- [同线换位](evidence/53211732075/physical/features/placement.json)重新验证两种配置规模、三档、显式求解器拒绝及撤回。普通版和静态版的[模型](evidence/53211732075/physical/models/default/report.json)[回放](evidence/53211732075/physical/models/static-orc/report.json)各自验证了 624,470 字节的独立多帧传输。
- 每套分别核对 [iCE40 的 30 份](evidence/53211732075/physical/ice40/paired.json)和 [GateMate 的 18 份](evidence/53211732075/physical/gatemate/paired.json)，无板且未签核。详见[全部原件](evidence/53211732075/physical.tar.xz)、[解释器](evidence/53211732075/skill-default.log)与[静态 ORC](evidence/53211732075/skill-static-orc.log)技能复验。

## 直接比较面积档与时序档 · 53216334886

[Actions 53216334886](https://github.com/DreamZora/xumi/actions/runs/53216334886/job/164796527905) 使用 [`1be9b520`](evidence/53216334886/revision.txt)。[普通版](evidence/53216334886/kit-default.json)与[静态 ORC 版](evidence/53216334886/kit-static-orc.json)解包后，17 组结果一致。[九站点电路](../../stage195/compare/README.md)的外部引脚和资源数量没变，但换档后 LUT 和三条连线都换了位置。仅有资源总数看不出这次改动。

| [`device diff` 实际读回](evidence/53216334886/physical/features/comparison.json) | 面积三级 | 时序三级 |
| --- | --- | --- |
| LUT 站点 | `lane1` | `lane4` |
| 开关 | `a1 b1 q1` | `a4 b4 q4` |
| 模型限制项与裕量 | 建立 10 ps | 保持 25 ps |

两份 9 字节镜像相差 2 字节。把时序档的布局混入面积档时，两套程序均拒绝 `before/layout.json`；恢复后只凭器件描述和两个交付目录得到上表。限制项不同，不能把裕量之差当成同一路径的提速。

- [四轴初值](evidence/53216334886/physical/features/frame_axes.json)在紧凑配置路径仍还原 18,432 位；错序使 4,096 位错位，首错为第 7 位（从 0 起）。[普通](evidence/53216334886/physical/models/default/report.json)和[静态](evidence/53216334886/physical/models/static-orc/report.json)程序各自交付 1,259 帧，改逻辑只变动字节 312233、312480、312481；末帧 CRC 与填充损坏分别被拒。
- [独立片选](evidence/53216334886/physical/features/enabled.json)的两份事件回放均由解释器核对 16 个电平；[未知上电](evidence/53216334886/physical/features/power_up.json)的三个模式仍与显式全零分开。技能的[解释器](evidence/53216334886/skill-default.log)与 [ORC](evidence/53216334886/skill-static-orc.log) 各通过八组示例。
- 每套分别从 [30 份 iCE40](evidence/53216334886/physical/ice40/paired.json)和 [18 份 GateMate](evidence/53216334886/physical/gatemate/paired.json)镜像恢复行为。对应的镜像、电路、布局和报告一致。两族均无板，未签核时序。[物理验收原件](evidence/53216334886/physical.tar.xz)含全部 17 组、模型与四包结果。

## 裸镜像读回预登记 · 2027-01-02

起点 `75981398`。[镜像读取判据](../../stage196/inspect/image.md)沿用[上游已知的丢帧与错址故障](../../../docs/studies/pir-regressions.md)。原有解码、图审计和逐沿回放不变。本组另用空目录，只提供解包程序、运行库、明确的器件数据与一份二进制文件。无源工程、布局、报告和外部工具时也必须能完成 `device inspect DIR --image FILE`。错误时不能在标准输出留下部分查询结果；撤回后值必须恢复。

1. 手动 `pir` 及 `physical-kits` 共用[分区帧入口](../../stage191/README.md)。`6e → 4e` 时位 1 保持 1，逻辑行 2 变 0；只给接收方独立编制包也须能读。帧组各测 ECC、交换记录、填充和截断；即使重算 CRC 也须检出结构错误。再测两种文件头校验、显式存储初始化的 9,216 位和 1,259 个主帧中的首位、末位及变更行；只查首位也要拒绝末帧损坏。
2. `physical-kits` 另取每套程序各自交付、已独立回放的三款 iCE40 工作负载与 GateMate 计数、掩码 RAM，均用种子 1。iCE40 按[独立协议读取器](../../stage175/native/layout.py)核对各分区首尾、跨字、非零位；15 个包应全部发出。GateMate 由[独立单片协议](../../stage181/native/frames.py)恢复 RAM 坐标、内容和路由位。21,231 条固定配方中须有跳过与裁零。只在未发该块时其初值位才可标记为未发送；另测显式全零 5,120 字节初值与未分配块的区别。破坏末端 CRC 后两款程序均须拒绝；完整原件恢复后核对相同位置。配置位相容不代表选中了物理模式。

`models/*/report.json` 的 `frames.image_only` 对照手写、分区、存储和重复帧，见[复查步骤](../../stage191/README.md#用公开命令从单个文件复查)。`{ice40,gatemate}/raw-images.json` 在原两族独立回放通过后记录每套程序的[裸镜像检查](readback.py)。`checked_bits` 是抽查的地址数，`omitted` 是其中被跳过或裁掉的地址数；`image` 的统计覆盖整个文件，不是硬件占用。GateMate 按各块最后一个非零字节独立复算裁零量，分别统计路由和逻辑两趟写入；显式全零 RAM 的 `transmitted_initializers` 应为 1，计数器为 0。

## 裸镜像检查结果 · 53226188380

[Actions 53226188380](https://github.com/DreamZora/xumi/actions/runs/53226188380) 的[受测程序](evidence/53226188380/revision.txt)为 `82d32371`。两套解包程序各独立回放 30 份 iCE40、18 份 GateMate，并从中各取六份只给文件和器件描述，按原解析器的位序和真实传输位置核对。重读之前先破坏校验，拒绝后恢复。每件产品的两套查询结果相同。另有 [PIR 验收](https://github.com/DreamZora/xumi/actions/runs/53226184791)和[后续标准 CI](https://github.com/DreamZora/xumi/actions/runs/53227155409)。

| [iCE40](evidence/53226188380/physical/ice40/raw-images.json) 与 [GateMate](evidence/53226188380/physical/gatemate/raw-images.json) | 镜像字节 | 实发 / 省略包 | 裁去尾零字节 | 核对位 / 其中未发送 |
| --- | ---: | ---: | ---: | ---: |
| HX1K | 32,216 | 15 / 0 | 0 | 28 / 0 |
| HX8K | 135,096 | 15 / 0 | 0 | 28 / 0 |
| UP5K | 104,086 | 15 / 0 | 0 | 28 / 0 |
| CCGM1A1 计数 | 8,030 | 204 / 21,027 | 3,078 | 35 / 33 |
| CCGM1A1 掩码 RAM | 49,456 | 1,101 / 20,130 | 20,562 | 39 / 32 |
| CCGM1A1 显式全零 RAM | 49,456 | 1,101 / 20,130 | 20,562 | 39 / 32 |

显式全零的 RAM 与含数据的 RAM 都发送了整块 5,120 字节；计数器没有该块。未发送位另含普通裁零。两套程序都检查了不带工程的源包与编制包、1,259 帧、9,216 个 RAM 参数和校验正确但地址、ECC 或填充错误的帧。[普通版](evidence/53226188380/physical/models/default/report.json)与[静态 ORC 版](evidence/53226188380/physical/models/static-orc/report.json)的 `frames.image_only` 保留明细。[两套交付](evidence/53226188380/physical.tar.xz)、[解释技能](evidence/53226188380/skill-default.log)、[ORC 技能](evidence/53226188380/skill-static-orc.log)均通过，无板卡或签核结论。

## 专用控制脚与复位优先

[Actions 53231421948](https://github.com/DreamZora/xumi/actions/runs/53231421948) 在 [`2f5ed41d`](evidence/53231421948/revision.txt) 用普通和静态 ORC 程序各执行 19 组定向检查。[控制脚](evidence/53231421948/physical/features/register_controls.json)新增同步清零与异步置一，分别得到 `1f`、`3f`；[独立预期与接线故障](../../../docs/stage-190-reset.md#同时核对停钟反相和关闭使能)覆盖停钟、反相和错误优先级。两套结果一致。

每套另有 [30 份 iCE40](evidence/53231421948/physical/ice40/paired.json) 和 [18 份 GateMate](evidence/53231421948/physical/gatemate/paired.json) 镜像通过无板回放。[完整原件](evidence/53231421948/physical.tar.xz) · [普通技能](evidence/53231421948/skill-default.log) · [静态 ORC 技能](evidence/53231421948/skill-static-orc.log)。

## 区内帧地址与数据位分别推进

[Actions 53233503614](https://github.com/DreamZora/xumi/actions/runs/53233503614) 使用 [`fcd23f17`](evidence/53233503614/revision.txt)。[普通](evidence/53233503614/physical/models/default/report.json)与[静态 ORC](evidence/53233503614/physical/models/static-orc/report.json) 的 `frames.bank_ranges` 均从紧凑声明交付 2,847 字节，逐字节等于三条显式记录。地址步长为零、来源超出 1 位、最后 1 位未覆盖时均拒绝，恢复后在原位置成功交付。另验[两族与19组隔离原件](evidence/53233503614/physical.tar.xz)、[普通技能](evidence/53233503614/skill-default.log)和[静态 ORC 技能](evidence/53233503614/skill-static-orc.log)。这里只验证[配置协议](../../stage191/bank-ranges.md)，不把两瓦片工程首次布线失败计作通过。

## 条件组读回与未传输位

[Actions 53236035677](https://github.com/DreamZora/xumi/actions/runs/53236035677) 的 [`0869eb99`](evidence/53236035677/revision.txt) 通过[对应的失败重放](../../stage191/conditional.md)。[普通版](evidence/53236035677/physical/models/default/report.json)和[静态 ORC](evidence/53236035677/physical/models/static-orc/report.json) 分别对照 34,816 字节的独立输入：各 4,096 包实发与省略，2,048 个末尾零字节由裁剪恢复。42 个观测点逐一核对实际值和是否发出，CRC 错误、重复组和残组均被拒绝，恢复成功。

同一修订的[全部原件](evidence/53236035677/physical.tar.xz)还包括每套 [30 份 iCE40](evidence/53236035677/physical/ice40/paired.json) 及 [18 份 GateMate](evidence/53236035677/physical/gatemate/paired.json) 无板回放和[普通技能](evidence/53236035677/skill-default.log)、[静态 ORC 技能](evidence/53236035677/skill-static-orc.log)的八项检查。

## 带地址的数据字与两层逐列校验

[Actions 53242013126](https://github.com/DreamZora/xumi/actions/runs/53242013126) 在 [`4066a6d3`](evidence/53242013126/revision.txt) 用[普通版](evidence/53242013126/physical/models/default/report.json)与[静态 ORC](evidence/53242013126/physical/models/static-orc/report.json) 各自交付独立算例。`frames.words` 的 60 字节逐列校验与 52 字节带标签校验分别检出 7、8 份坏镜像，另核对 5 种错误声明及同位置恢复。各自还包含 [30 份 iCE40](evidence/53242013126/physical/ice40/paired.json) 和 [18 份 GateMate](evidence/53242013126/physical/gatemate/paired.json) 无板回放。[隔离原件](evidence/53242013126/physical.tar.xz) · [普通技能](evidence/53242013126/skill-default.log) · [静态 ORC 技能](evidence/53242013126/skill-static-orc.log)。实物列、命令和时序覆盖按各自专项判定。

## 表脚按物理顺序声明

[Actions 53247056080](https://github.com/DreamZora/xumi/actions/runs/53247056080) · [受测修订 `c224169b`](evidence/53247056080/revision.txt)。两套程序用[五输入表](../../stage188/reachable/README.md)从真实镜像恢复 32 行。三个面积档选 800 ps 的慢线，其余六档选 200 ps 的快线。[两套结果](evidence/53247056080/physical/features/reachable.json)都能在换输入后重排真值，检出故意写反的第 4 行、断开、反向、错误极性、短接和配置冲突，最后恢复原镜像。

每套还通过 [30 份 iCE40](evidence/53247056080/physical/ice40/paired.json)、[18 份 GateMate](evidence/53247056080/physical/gatemate/paired.json) 无板回放及技能的八组工程（[普通版](evidence/53247056080/skill-default.log)、[静态 ORC](evidence/53247056080/skill-static-orc.log)）。[交付原件](evidence/53247056080/physical.tar.xz)不含厂家数据包。实际器件的时序签核与硬件运行状态都未改变。

## 原生反查：候选同时相容，不等于同时驱动

[Actions 53251758410](https://github.com/DreamZora/xumi/actions/runs/53251758410) · [`cf3ac622`](evidence/53251758410/revision.txt) · [对应 PIR 回归](https://github.com/DreamZora/xumi/actions/runs/53251754807)。两份隔离程序从[原始字节](evidence/53251758410/physical/features/inspect.json)核对带反相的平行边。对同一根线，`6e`、`66`、`67`、`6f` 分别有 2、0、1、2 条相容入边。最后一份的反相边在位 7 被排除，前一项位 4 仍匹配。错号、未知名称和截断后换回编制包均恢复。

[完整回放](evidence/53251758410/physical.tar.xz)含每套 30 份 [iCE40](evidence/53251758410/physical/ice40/paired.json) 和 18 份 [GateMate](evidence/53251758410/physical/gatemate/paired.json) 无板镜像，技能八组在[普通版](evidence/53251758410/skill-default.log)、[静态 ORC](evidence/53251758410/skill-static-orc.log)均通过。另以同修订普通版对应的 [TD 已有原件](../../../docs/stage-194-eg4-pins.md#从原生程序查整机镜像的相容输入)区别局部开关相容和真实物理导体。

## 大镜像回溯后，短路由也要复查

2027-01-02 UTC，基线 `ed505007`。按[公开反例](../../stage197/tdroutes/network.md#对照单位大配置图的回溯结果)和[求解器交接风险](../../../docs/studies/pir-regressions.md)，用[原异或模块与接脚](../../stage184/description/examples/)和 `repair.toml` 做隔离交付。查看 `physical/features/repair.json`。这是合成图，不代表实物时序。

三个引脚和无入边的近表都在 (0,0)，可用表在 (64,0)。显式整网抽样应拒绝，默认入口要从同一可行位置恢复。中继线编号小于 a 的源线，原回溯先找到两跳；直达和输出各占一个共享通道。手算预期如下：

| 输入条件 | a 到表的路径 | 全电路开关数 | 前两字节 |
| --- | --- | ---: | --- |
| 两个通道可用 | 直达 | 3 | `63 80` |
| 仅一个通道可用 | 经中继 | 4 | `6d 80` |
| 两个通道，直达反相 | 经中继 | 4 | `6d 80` |
| 两个通道，两条入口都删去 | 拒绝，不发布目录 | — | — |
| 恢复原图 | 直达 | 3 | `63 80` |

镜像高位先发，地址 0～3 为异或真值；4、5 分别启用中继两段，6 启用直达，7、8 接通 b 和输出。所有开关均显式写 1，未用时保持 0；反相直达未选时不导通。131,074 字节的其余部分必须全零。先从字节独立核对四行和驱动，再对照实际布局与每条网的开关，撤回后对照完整交付件。

## 放置恢复后仍需检查捷径

[最终双构建 53259123605](https://github.com/DreamZora/xumi/actions/runs/53259123605) · [修订 `2eb75652`](evidence/53259123605/revision.txt) · [PIR 及实物回归 53259120566](https://github.com/DreamZora/xumi/actions/runs/53259120566)。[两套结果](evidence/53259123605/physical/features/repair.json)中，直达使用 3 条开关，前缀 `63 80`。降低可用容量或反转单条边则改用 4 条开关，前缀 `6d 80`。两路皆断时拒绝，恢复后原件逐字节相同。另复核[同一 EG4 图](../../../docs/stage-194-eg4-routing.md#同一张图不预选路线为什么同块直达也要-111-跳)和[九档中的过慢捷径](../../../tests/fabric_site_order.rs)。

每套均核对 30 份 [iCE40](evidence/53259123605/physical/ice40/paired.json)、18 份 [GateMate](evidence/53259123605/physical/gatemate/paired.json) 无板回放，技能的八组样例在[普通版](evidence/53259123605/skill-default.log)、[静态 ORC 版](evidence/53259123605/skill-static-orc.log)全部通过。详见[同一批原生交付](evidence/53259123605/physical.tar.xz)。

### 同一进位信号分别驱动 CI 和反相器

[双构建 53313695746](https://github.com/DreamZora/xumi/actions/runs/53313695746)与 [PIR 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404)使用同一修订 [`b8f04b7f`](evidence/53313695746/revision.txt)。普通版与静态 ORC 各完成 25 组。[三位加一](evidence/53313695746/physical/features/adder_entry.json)九档镜像均为 `1d`，八个输入依次得到 1～8。慢角最低位与最高位的建立余量分别为 910、800 ps。遮断和反接两个入口均拒绝，表行倒置在输入 0 处错成 0，恢复后通过。

[两套交付原件](evidence/53313695746/physical.tar.xz)各包括 30 份 iCE40 和 18 份 GateMate 无板回放；[普通版](evidence/53313695746/skill-default.log)和[静态 ORC](evidence/53313695746/skill-static-orc.log)的技能示例各八项通过。三脚真实接线的[同机对照](../../../docs/stage-194-eg4-helper.md)单列。

### 单独使用使能和输出副本，不足以证明两者可组合

[双构建 53316125342](https://github.com/DreamZora/xumi/actions/runs/53316125342) 的[修订 `27f29b90d`](evidence/53316125342/revision.txt)在两套程序上均通过 27 组检查。[双状态](evidence/53316125342/physical/features/mixed_controls.json)中三个面积档均为 `d6`，另六档为 `e6`，缺弧或慢线超限时改用快线。[三脚分频器](evidence/53316125342/physical/features/output_shadow.json)用显式异或，每稿 76 组输入通过，移除独占寄存器或反相器均拒绝。两份程序各完成八个技能示例和[两族 48 份无板回放](evidence/53316125342/physical.tar.xz)。

同一修订的 [PIR 53316120914](https://github.com/DreamZora/xumi/actions/runs/53316120914) 在更大的分频器上改用条件翻转时失败。这个失败没有被前述两组分别检出，故另用[未改源码](../../stage190/reset/output_shadow/README.md#四种简写必须在同一份电路成立)检查所有修改同时生效。

### 整体计时不等于缺弧按零处理

[双构建 53317997931](https://github.com/DreamZora/xumi/actions/runs/53317997931)用 [`b1e01e9ed`](evidence/53317997931/revision.txt) 在普通和静态 ORC 上各通过 28 组。[同导体输出](evidence/53317997931/physical/features/egress.json)的镜像是 `0b`。慢角输出建立 / 保持余量为 4,857 / 4,990 ps，快角为 4,882 / 4,982 ps。只去掉慢角的早界时恰好缺一项。两套程序还各完成八组技能复验和[两族 48 份无板回放](evidence/53317997931/physical.tar.xz)。

同版 [PIR 回归](https://github.com/DreamZora/xumi/actions/runs/53317993283)的行为检查通过，测试夹具的固定大小分组未通过静态检查。[后续修订](https://github.com/DreamZora/xumi/actions/runs/53318443495)改用五元素数组切片并断言没有剩余输入。真实 P23 的[输出路径复核](../../../docs/stage-194-eg4-timing.md#垫延迟只计一次)仍保留缺失的外部窗口。

### 参数修改后，常驻与重新打开检查点都复用

[PIR 53321516932](https://github.com/DreamZora/xumi/actions/runs/53321516932) 和 [双构建 53321520958](https://github.com/DreamZora/xumi/actions/runs/53321520958) 使用 [`fdd897e96`](evidence/53321520958/revision.txt)。普通与静态 ORC 各自完成 29 组，[固定门和可编程表一起改号](evidence/53321520958/physical/features/fixed_cut_edits.json)时，`KEY=3→0` 的常驻请求和跨进程检查点改参都复用了 56 个站点。镜像从 `08 00` 变为 `01 00`，非法的 4 被拒绝，撤回后复用并还原 `08 00`。逐项对比当次干净交付的单元、布线、时序报告和镜像。

[两套原件](evidence/53321520958/physical.tar.xz)各有 30 份 iCE40 和 18 份 GateMate 无板回放；[普通版](evidence/53321520958/skill-default.log)与[静态 ORC](evidence/53321520958/skill-static-orc.log)的技能复验各八组通过。[EG4 同机复验](../../../docs/stage-194-eg4-edits.md)沿用真实器件上的 57 个站点，单独核对。

## 一个逻辑常量跨两个隔离区

第 30 组 `features/constant_exits.json` 的独立判据（起点 `fe0d811fe`）。用 520 个输出脚和两个同值物理出口，规模超过小图枚举门槛。每个偶数脚只有左源可达，奇数脚只有右源可达，但左右源的几何坐标都靠近另一组负载。每条支路一位使能，第 527 位初始为 1，右源使用时清零。

- 输出全零或全一时须实际使用两个源、520 条支路。每个源各驱动 260 个接收脚；逐脚恢复来源和电平，镜像应为 65 字节 `ff` 和一字节 `00`。任选一个必要入口切断或只给一个源的容量都不能交付。
- 一处可达全部负载时仍只用一个源，最后一字节为 `80`；不能因存在多处同值出口就复制。恢复隔离图后，重新检查原字节与布线。见[上游反例](../../../docs/studies/pir-regressions.md)中的有向接线、共享驱动和实际配置核验。
