# EG4：七稿都改对了，整片还缺什么？

2027-01-02 UTC · 基线 `310d2fcd` · Xumi [`d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939) · [原七稿](../joint.md) · [上游风险](../../../../docs/studies/pir-regressions.md) · TD 2026.2_SP1，EG4S20NG88，NA。

## 预登记

1. 以扩展包同一份原生分频灯的七稿复查。把 936 个时钟、控制和逻辑字段、26 个寄存器取数、18 个焊盘位、1,947 个路由位追到各组原始声明和实际包。独立检查固定写入、表行、同址备选、开关字段、受控共享和可能未写的选择。声明意图与实际位值分别检查。改动量不得替代这 2,927 个位置逐一核对。
2. [Project Tang 的料号表](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L32-L45)给出的传输帧位数和数据库位数不同；全部 1,259 × 488 × 8 = 4,915,136 个**实发主帧负载位**均须纳入，不能先扣掉每帧 12 位再判相等。[#7](https://github.com/mmicko/prjtang/pull/7)与主线在头部校验和保留内容上有差异，不能用重编码作为独立证明。先按[独立读取器](../../td/frames.py)核对 TD 包括头、命令、帧、填充和两种文件校验的完整传输；另检查原生 EC 至主帧末尾投影，不为其补上 TD 的头尾或外围。
3. 对照 [`b7a7f439`](../evidence/b7a7f439/report.json) 的窗口与重载输入，七稿顺序为 base、zero、clock、both、one、single、restore。预期每稿在窗口内均无误，逐位变化集合必须相同，较首稿变位依次为 0、2、49、51、51、2、0。七份 TD 传输的窗口外位值应保持不变；将未归属的实发 1、未归属的实发 0、不同稿中发生变化的位置及其分布分别统计。**未归属的 0 不等于已经生成正确。**
4. 用[另存的 36 项 TD 样本](../../td/README.md)按序增加同源码换策略或种子的分频灯、手写灯、串口三组证据。首个同名默认布局与重载原件需先核对全部主帧。其余逐组统计窗口外首次观测到不同值的位置；按原灯位值区分由 0 变 1 或由 1 变 0。未改变的区域不能作为芯片默认，也不能把换设计后在相同地址的变化归因于原设计的具体开关。
5. [VPR genfasm 未使用字段可能不报警](https://docs.verilogtorouting.org/en/latest/utils/fasm/)，[FASM 的不写与清零也不能混为一谈](https://fasm.readthedocs.io/en/latest/specification/line.html)。删除低电平写位、把同值的地址移给另一组、引入同址相反写、遗漏可写表行、补入未归属的预置位或额外固定命令，都要在声明核对时拒绝。另在内存中模拟从 TD 复制一个未归属的 1 并修正帧校验；即使更接近原件也要拒绝。交换一处受检值、插入未归属变化、截断传输、换成完整 TD 文件均应检出。最后重读原始与撤回稿。
6. 只在获准的 TD 对照主机、CPU 3、断网隔离进程中只读核对已有原件。禁止挂载厂商程序、许可、设备或生成配置文件；公开结果限自编程序和合计数。已验证的窗口和实物可下载的整片文件分开判定。

## 只读复跑

在获准的 Linux 对照主机使用 Python 3.11+、bubblewrap 和已归档的 TD 对照输入。`ARCHIVE` 为主树的 `.archives/through197`。不挂载厂商软件、安装或许可，不接触硬件。只读核查已交付文件，不重做布局或烧写。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-new"
```

只接受全新输出目录。输入由[入口](__main__.py)逐文件挂载：

- `tdcarry/join-1`、`join-prod-1`、`join-plans-2`、`join-td-1` 和 `join-audit-1` 是[联合交付](../joint.md)的 data、native、plans、loaded 与 read。另见[各组原始交付](../README.md)及[路由组](../../tdroutes/divider/README.md)。
- 早期范围及新增归属来自 `tdcarry/model-1`、`select-cal-3`、`routing-extended-prepare-1`、`editable-3` 与 `tdpads/production` 的声明。可编程表只取其映射规则；每稿参数从实际交付读取。按活动资源逐项复查重叠写，同一站点的备选状态及未选开关不累计为本次写入。未被选用的时钟支路单列。
- `td/20270101-066b90fb` 为[36 份原件](../../td/README.md)。[检查器](check.py)先核对已归档的报告，再独立检查实际输入、布局、原生投影和完整 TD 文件。固定读取器与原汇总一起绑定在 `310d2fcd`。异常时查看私有 `private.log`；不从失败的部分报告认定覆盖。

## 扩充时必须能证明没有丢掉旧窗口

2027-01-02 UTC · 起点 `24d9a7db`。已知 2,927 位之外存在 398 个 1。沿用[同址冲突和无依据省零](../../../../docs/studies/pir-regressions.md)反例。本次先固定两项独立复核：

- 在[原生两种布线](../joint.md)之间检查覆盖的严格包含。由 57 接收端扩大到 73 接收端，允许新增 640 个位置。按实际图中激活的写入核对归属，不从 TD 或差集倒填，要求旧位置逐一相等、每个新增位置都按独立审查的码值复现，含零值。七份均不得出现其他变化。重复占用旧字段、不同新增组共享一处、错误位值、移动既有写位、无依据的 1 与漏写必须分别拒绝，撤回原件后恢复。
- 只在逻辑网格内平移已有的 1,042 个路由候选位、192 个真值行位置及 24 个触发器控制位置。使用已有[路由校准及新增 340 种接法](../../tdroutes/divider/README.md)，不重训。先独立核实原 73 条端到端路径对应的 1,947 个地址，保持原证据边界。对 398 个差异按候选落点分组；无坐标、同址多义、目标端未出现、有端点但来源缺失或同码、完整码与实际接线相符分别统计。表行与额外借表的关系要检查全部行，不能只数置一行。若发现命中已知模型但读值不符的候选，列出失败，不能自选有利解释。落在候选范围不等于已恢复该接法，未变位也不能据此写入。

## 多个增量能否同时采用？

2027-01-02 UTC · 基线 `dd589ae5`。扩展原 2,927 位的预算复查，不能将各包自报的新增位数直接相加。[FPGA Interchange #76](../../../../docs/studies/pir-regressions.md)说明局部选择可能相互覆盖；同一码有两个解释时也不能当成两份可用位置。

- 先按同一份 TD 目标分别复查 14 路复位、36 路常量、P23 后段、普通数据补线、模式、低位辅助表接线。最初的复位短路线和后续完整路线只能计后者，P23 后段与复位控制共用的干线只计一次。低位辅助表的旧 16 行拆成独立表不能再算新增。P23 单改方案的归属只与原始同条件稿对照，不能与另一组不同的 KEY、INIT、时钟或垫属性混用。遇到尚未交付或未匹配的稿件保持未测，不补算。
- 候选分别给出已归属旧位置、独立声明的新码、实际写入及对应影像。对位置集合的交集同时查重数和位值；同值相交仍拒绝直接合计，不同值相交另外报告冲突。判断必须覆盖全部 0/1，不能仅以减少了多少个 1 判通过。各稿分别核对投影外仍未知的 1 与实际原件；报告多个**独立包**可能减少的数量与**合并交付**分开。
- 额外反例包括把旧位当新增、两个增量重用为同一组、同值重叠和反向重叠、删掉一个零写、少写一个一、额外增加未声明的一、漏原有字段和错误帧宽。还原后重查。诊断保留在私有目录，汇总只列计数和判据，不生成或传递器件位表。

### 核对多个已产出的包

使用[独立增量检查](increments.py)。接收端扩充后按实际归档号指定 `--routes N`（`union-prepare-N` 和 `union-native-N`）、`--modes N`（`modes-model-N` 和 `modes-prod-N`），合包写作 `--combined RUN=组名,...`。未指定的候选不参与核对。指定后缺少文件、修改了已知位置、漏写零、越界或同址多义都拒绝。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-union86-new" \
    --routes 1 --combined 3=reset,ties,output,routes
```

- 原生基线、七份 TD 传输同前。复位用 `reset-plan-2`、`reset-native-2`；固定输入用 `tieoffs-model-2`、`tieoffs-native-2`；辅助表用 `helper-graph-1`、`helper-native-1`。由各组[原始增量声明](claims.py)限定允许写入的范围，不统计重分组的旧位置。
- 输出接线用 `tdpads/plan-2` 和 `native-2` 首稿。先以 `direct-2` 首稿逐帧确认共同参照，再用 `control-read-1` 另存的五组控制值检查选中路径。备选接法的相反值不是工作点的另一处写入。它在其他稿的计数必须取自当稿实际包含此组的合包。
- [复核函数](scope.py)的 `audit_expansion` 输入依次为原生旧投影、新投影、TD 的解帧负载、已验地址集和按归属分组的绝对地址到电平的映射。传入 `committed=` 指定由实际站点和开关选中的增量写入，核实零值没有遗漏。未传入时结果明确标示为未核验写入。离线挂载本目录 `check.py` 为 `/prior.py`，其余读取器取自 `tdclock.mesh.inspector()`。

### 复位、常量和模式共同使用时，不能依据数量或同值免检

`0597c382` 在 `--routes 2 --modes 1 --combined 5=reset,ties,output,routes,modes` 触发 `same-value claims`，第一次汇总失败。固定输入原包和模式原包都在第 1、3、5 段各要求六个相同位置为 1。两边都写 1 不能说明它们能独立控制。单改模式时保持了布线，接线训练则没有分离这些控制。故这 18 个共用位置以模式站点为归属，不能计作线网的独立选择。其余接地位能否唯一解码仍需另验。

在 `1de4e0b7` 后追加复查：分别以两个未经修改的原包检查它们各自的**完整**请求。默认仍拒绝重叠。仅显式 `--mode-ownership` 时，要求两个原包和合包在这三个站点的同一位置、同一电平各写且只写一次，控制来自经异址及真实进位实验核过的 13 个站点；要求每站重合 6 位且为完整的 6 个置一控制。按模式优先只做归属重分配，不忽略其他重合，不改输入或输出。另测同值移到错站点、异值、漏字段和重复，拒绝后还原。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-union87-new" \
    --routes 2 --modes 1 --mode-ownership \
    --combined 6=reset,ties,output,routes,modes,helper
```

这里对照 `modes-verify-1`、`modes-model-1`、`modes-prod-1` 及第 6 份合包。去掉 `--mode-ownership` 将按原条件在同址处拒绝，不能用开关跳过冲突检查。只有三处原站点上的这组控制允许重分配，三组之外的同值覆盖仍拒绝。

### 反查剩余的 1，保留同码和无从判断的位置

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.extend \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-grid-new" --combined 6
```

`extend` 使用原七稿的 pilot、expanded、原分频灯路径校准及 `routing-verify-1`，另挂 `tdclock/5db6a3ee/training.json`。可选 `--combined` 只进一步查看指定合包的首稿；须先用 `increments` 核实该包实际属于哪些组。以 `--routes 3 --modes 1 --mode-ownership --combined 7=reset,ties,output,routes,modes,helper` 复查普通接收端增加到 88 个的第 7 份合包。

### 同址的 14 个控制候选和网格之外的 1

2027-01-02 UTC · `1644e6963`。在首份六组合包的漏位中有 14 个控制候选，数量与当前 14 片寄存器相同。已知[常量使能单改还会改变其他位](../../../../docs/stage-194-eg4-clock.md#常量选择为什么不能套用单一位码)。不能把候选数相等当成确认。固定如下检验：

- 从站点绑定、接脚和 PNL 逐个核实使用的控制身份，按 `tdclock/217761e7` 的常量选择码平移到目标位置，既要检查已有的极性候选，也要检查全部其余码位。与原始声明、各个工作点、不同片区和 TD 主帧逐一核对。若同一位也归其他接线所有，按完整请求查重，存在冲突则停止，不做择优。
- 多站点重复与共享触发器先去重，分别拒绝漏零、改值、换站、与其他组冲突；撤回后重读。只有原生实际写过的位才计覆盖。未使用的脚位能否解释网格模型外的差异，按同位置的四种脚策略整帧变化集求交；余下的位不能推作默认。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.control \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-controls-new" --combined 7
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.control \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-fields-new" --combined 8 --prepare
```

第一条用 `tdclock/5db6a3ee` 的触发器极性定位和 `tdclock/217761e7` 的常量使能整组控制。未用脚对照取自 `tdcarry/transport-cmd-pads-1`。第二条不挂载目标设计的 TD 位流、布局与接线，也不挂载目标设计的原生交付。只使用原器件站点、另存的控制训练码及坐标校准输入，在本机新目录写出按物理站点名组织的观测字段 `extra.json`。每个寄存器的两种复位状态使用同一个使能字段。同片两个活动状态重复要求相同值，按不同位置计。只适用于本实验中已证明恒使能的站点；不能应用到任意有使能输入的触发器。

```sh
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-taps-new" \
    --routes 4 --modes 1 --mode-ownership \
    --combined 8=reset,ties,output,routes,modes,helper,taps
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-enables-new" \
    --routes 4 --modes 1 --mode-ownership \
    --combined 9=reset,ties,output,routes,modes,helper,taps,enables
```

第 8、9 份合包额外核对 `modes-taps-check-1/data/extra.json`，第 9 份再核对 `whole-fields-1/extra.json`。控制字 38 位全部置一，没有可删去的零；遗漏零写的反例由同一审核入口对复位组执行。

### 剩余 49 处中，究竟几个和时钟有关？

2027-01-02 UTC · `ba6871f9d`。首轮反查中有三个 1 命中完整的时钟网候选码，尚不知道是否代表三个不同的物理选择。沿用[错把普通网中继当成时钟、末用户退出后不关分支](../../../../docs/stage-194-eg4-clock.md#分频灯最后一个片内用户离开公共干线还得留着)及同值重叠反例。先核实实际分组，再决定能否接入。

- 对 connected-9 的七份合包，用 TD 对应的逐稿接线判断实际来源、位置、目标、同网端点和启用条件。候选来源只使用既有校准，不从本次传输拟合位置以外的信息。每个候选必须检查完整配置字、错接来源、同码多义、旧字段重合、激活/停用、末用户和恢复；即使与时钟网同名也不据此认定为独立的轨道选择。
- 以[已归档的 108 + 72 份布局](../../tdroutes/divider/README.md)逐目的复查，分开列出仅在固定位置相符、同导体迁移、普通网共用、未接或未见、未知码和矛盾项。若是共用干线，在取得独立激活证据前不能放到单个用户。保留不同来源恰好相同的例子，不当作唯一解码。
- 同时按真实复位接入导体核对 14 片的完整 SRMUX 请求，包括既有极性位及与原接线的交集。用已有位置预测器把其余未知的 1 与活动逻辑及旧的共享段分开，保留无法定位的位置。仅汇总交集，不能作为默认值写入。

`b5ae1aae0` 初次读取在片内改用 0 轨时未找到对应码。原有 3 轨记录不能替代 0 轨。先固定 3 个 L 半块实际使用的六位字作为检查范围，0 轨只用独立双寄存器样本的第一处提取同一组既定位址的值，第二、三处与每处四种组合必须独立复现。不能把属于原四位码的翻转位置再计一次。仅当 0、3 轨对照、原 180 份布局和目标七次换轨都能复现时，才将两轨共用的额外设置交给接线所有者。若只有某些位随用户选择变化，整组作为观测字处理，不能按位推断开关。

初次检查的时钟候选共 3 处，各自都在不同的 L 半片。进一步固定检查：按三处接收端的实际使用，验证同位置未使用时的完整六位读值与混淆情况，复位端另查导体的相对位置。如果未使用也出现相同码，不以该字判断是否激活。将校准中独立于旧窗口的位写在实际开关上。第 9 份合包以后的复核同时要求全体活跃分支都正确，挂接到备选开关不能代替实际使用。将整个未用脚组删除、只漏掉一个零值、换到错误的触发站点或让两个同址不同接线同时计数，都须拒绝。部分读值一致而未激活、放错站点或组合冲突不能判定通过。

```sh
run=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.clock
     --archive "$ARCHIVE" --combined 9)
"${run[@]}" --out "$ARCHIVE/tdcarry/whole-clock-new" --delivered 11
"${run[@]}" --out "$ARCHIVE/tdcarry/whole-switches-new" --prepare
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-merged-new" \
    --routes 4 --modes 1 --mode-ownership \
    --combined 11=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused
```

读回用三份同块双寄存器、[两个批次 180 份布局](../../tdroutes/divider/README.md)、起点为第 9 份的合包。只有 `--delivered` 另挂待验证的新合包；校准时不用它。制备额外字段时只给出原接线、器件声明和独立训练输入。原始位置按 `tdroutes/clk-mux-td-1`、`clk-mux-td-2` 和[程序中的挂载表](clock.py)指定。复核第 11 份合包使用 `whole-switches-1/extra.json`、`edge-fx-3/private/exits.json` 及 `transport-policies-2/fields.json`，分别对应时钟和复位、过表出口、未用脚配置组。通用增量复查用 `increments`；另查活动用户与备用轨不能混用时用 `clock`。

### M 半块入口是否同样需要两轨共用的设置？

2027-01-02 UTC · `27ab63ab7`。第 11 份合包通过 L 入口、复位及配置组复查。按随后已有的独立 M 入口实验，继续检查六对分支、预期新增 6 个 1。无论 0 轨还是 3 轨，同一对的共同要求都须完整。七稿不仅核对实际置一的地址，还须从交付报告与有向接线选出该稿正确的轨号。将请求挪到未用开关、删掉共同位或改成反值均须拒绝。对两组入口不得从静态位值猜用户。如果其他增量也合入，分别按独立声明核对，不相互冲销。

### 主帧字节相同不等于整片模型覆盖

2027-01-02 UTC · `ccdae950d`。从已有第 11 份合包的实际交付定位出三类同值复用：同片两只触发器共享控制、同一 P23 接线多跳要求相同码、配置组在 LED 的既有写位上触发。均按唯一物理位置计数，不重复增加。后续累计前，固定检查：

1. 逐个列出激活资源的物理写入来源，包括表行和配置组。上述三类只允许完整的同片配对、相同网络的指定多跳和真实的 LED 触发位置，不允许任意重复同值。核实 68 处共享寄存控制、29 处 P23 路径复用和 1 处触发位置，合计 98 处多重请求、额外 124 次要求。若新组也要求共享，先单独按归属复核，不得静默去重。
2. 允许未写的是该工作点未启用的时钟干线和列分支，按真实轨号和用户重算准确位置；这 8 或 3 个零仍须验证。旧组和新组分别核对，遗漏激活的零、重复同一开关、跨片同值、添加未声明零、漏选时钟和解除最后用户均须能被发现。
3. 分别列出主帧逐字节是否相等、未归属 1、未归属 0、额外置一、实际写入位置、未激活的已测位置、完整传输是否相等。核对 4,915,136 个实发主帧负载位的分割恒等式。即使所有 1 全部相符，未知 0 不能转为已实现，片外命令与尾部不能推定成功。不得用实测镜像填充默认值。

第 12 份合包沿用上面的 `increments`，增加独立输入 `modes-ingress-analysis-2/data/extra.json`，完整选项为 `--routes 4 --modes 1 --mode-ownership --combined 12=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused,ingress`。用[库存复查](inventory.py)分别核实选中写请求、允许复用的位置、仅核实读值的未选时钟位和其余主帧位置。

`55659f232` 之后如再加入两个输入、全局时钟上游、P23 激活和单独的配置组，要求原有 98 处共享完全保留。新增的共享仅允许另一组在时钟输入焊盘的第一处既有写位上触发。核实 2 个独立配置值仅属于该组，不按单一焊盘复用推断整组成立。检查旧的 P34 接线已经断开，实际路径依次经过两个新增开关再到旧干线入口，两个开关在同一条钟网上生效。故意保留旧入口、把第一个选择换到另一张网或删除一处配置都必须拒绝。

第 13 份合包的 `increments` 另挂 `tdcarry/transport-inv-train-2/data/fields.json` 与 `tdpads/activation-1/data/extra.json`，按 `--routes 4 --modes 1 --mode-ownership --combined 13=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused,ingress,boundary` 核实。以第二个独立配置组必须在活动 P34 上绑定作为额外条件，不能只在图上统计。

`26d1b0642` 后追加 [14 个开关控制](increments.py)，从 `tdcarry/modes-arc-fields-1/data/switches.json` 单独读入。保持旧图中选择的源和目的以及路由网络一致，既查接收端末跳，也查中间长线。14 位须逐个归属实际生效的开关，不允许同值挪给旁边的开关或把旧位误认成增量。故意交换两处同值设置，仍应在所有者核对时拒绝。

第 14 份合包按 `--routes 4 --modes 1 --mode-ownership --combined 14=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused,ingress,boundary,arcs` 核实。读取第 13 份的实际站点与路由，核对上次选择仍保留。

### 靠近最后一个差异时如何防止表面吻合

以 `c7382fcfa` 的 5 个残留位置为界。继续累计时，检查原分频器及六个基础增量的**所有**站点和开关写入清单，包括未选备选。只允许 16 行从原首段移至低位辅助表。漏掉未选开关上的零、将其转到另一个开关、同一条目重复两次、改写程式表行地址，都不因当前稿字节相同而放行。核对每份 TD 的 EC 包至第 1,259 个主帧末尾（含所有长度、帧校验和填充）与原生交付的原始字节并列出相等帧数，同时单列主帧负载、实发文件和未知位置数。不得通过忽略不匹配的启动命令或自行拼接 TD 头尾来声称文件相同。若新的控制来自已有站点或开关，必须有它自己的独立校准输入，检查完整请求而非只取与 TD 差值相同的部分。

`072e89559` 后追加 P23 复位的末段控制：两条已校准支路的同一个新增位置，末端相同但来源不同。原有 14 个开关的选择不可改变。完整合包要求两条备选声明都存在、同址同值，本次只实选第一条，不能把备用支路当作重复请求；若改挂到错误的同值支路，即使实发字节相同也须拒绝。任何后续同片共享设置都必须在原备选和两个实际用户之间核实，不能把单独试验中未定性的差异写入。

第 15 份合包同样运行 `increments`，新增的独立输入来自 `modes-reset-2/data/switches.json`。使用 `--routes 4 --modes 1 --mode-ownership --combined 15=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused,ingress,boundary,arcs,pad_reset`。这里是七稿，对照旧写位和备选支路；另一个改走备用支路的试验按该试验自己的接脚输入判断。

### 若剩余实发位由同一物理站点多个用户共同请求

`4c1f214b1` 的第 15 份合包还差 4 个 1。若后续独立实验能确认这些位置的归属，要检查站点选择、同片其他用户、低电平和闲置行为的证据；收录时按实际归属单列并检查每个位置的一致性，不把写 1 当作开关已连通。最后增加一项反例：即使主帧字节相等，加入一个未标定位置的显式零不得通过。撤回后从交付的原始帧核实，不能把首稿结果当作七稿结果，不能把未知默认值合并进已核地址数。

若加入 L 切片的恒使能补充设置，按 `3cf437cd0` 的判据执行：要求原恒使能实验中恰好 16 个只有两位的候选补足到三位，清零/置位、同片另一位各只有同一补充设置，4 个片、8 个实际用户，净增 4 个物理地址、4 次同片重复要求。不得缩减已有 68 处同片复用。若所有主帧都相符，显式翻转一个未识别的零应引入窗口外的 1，在该位置增加同值零写也必须拒绝。掩码内恢复后核对完整地址分割，仍不认定为空白器件的默认。

### 第 16 份合包：复查七次实际交付

追加 `modes-enable-fields-2/data/sites.json`。此前有外部 CE 接线的实验只能看到两处共同改变，不能确定没有 CE 接线时的所有控制。独立反向对照见[新增控制试验](../modes/outside/README.md)。完整命令：

```bash
taskset -c 3 python3 -B -m experiments.stage197.tdcarry.whole.increments \
    --archive "$ARCHIVE" --out "$ARCHIVE/tdcarry/whole-complete-new" \
    --routes 4 --modes 1 --mode-ownership \
    --combined 16=reset,ties,output,routes,modes,helper,taps,enables,leaves,fx,unused,ingress,boundary,arcs,pad_reset,l_enable
```

[汇总](evidence/a6836f1da/complete-records.json)按 `inventory` 逐稿列出实写位置、同值共享、未用支路、未知 0 和 1、主帧记录、EC 数据段和完整传输的独立判断。`retained` 核对原始固定请求、未选开关与辅助表位置。原始位置数据不上传。若校准编号改变，请选独立的新输出路径并显式复核输入；既有报告仍绑定原修订与原归档。
