# EG4 双寄存器控制：哪些变化跨位置仍能辨认？

2027-01-02 UTC，起点 `2bc73e56`。[第 189、194 阶段](../../../docs/roadmap.md#第-184-至-197-阶段) · [跨位置训练](../tddata/sites.md) · [独立逻辑表](../tdhalves/README.md)。只用获准的本机隔离环境中 TD 2026.2_SP1 与同机 Actions 构建，受限数据只存私有目录，不连接设备。

## 预登记

1. 依照 [UG301 v1.5 §19、20](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf)，以同一 slice 的两个 MI 输入驱动两个独立 FF。EG4S20NG88、NA、种子 1、单线程，输入 a、b 分别接 P2、P3，片上共享使能 c 接 P4，复位 d 接 P5，主钟接板级晶振所在的 P34，两个 Q 接 P10、P11。单独检查导入及实际晶振管脚、控制来源、位置、两个输出与 FF 类型。不能由寄存器计数推定接线。
2. 在 x1y56 的 z0、1（M）与 z2、3（L）各自校准。原稿上升沿、同步高有效复位、使能高有效、两位都清零；每次只改一项：反转时钟、异步复位、反转复位、反转使能、只置位第 0 位、只置位第 1 位。原厂流完整生成后，用 PNL 每个实例、每条有序路线和实际属性、门级和布线后网表逐一定位差异。若端点或路由也变动，不把全部位差归于该参数。检查 SDF 的边沿、数据和控制弧，缺失的项单列，绝不用 0 代替。禁止将无告警、某个名称、完整时间报告推断为真实硅片动作。
3. 使用[原跨址坐标](../tddata/sites.md)的位移规则，在 x3y54 和 x38y4 分别按四个 z 检查。先冻结各字段极性和位置，再采集原稿、六项同时翻转、时钟反转且使能反转且只置位第 1 位、异步低复位且只置位第 0 位，以及撤回。对每组的完整主帧负载、局部 CRC 和文件校验核验；除预期位之外的变化须逐组保留。复核两片 M 和两片 L 的同组选择、与 192 个逻辑表位位置互斥。验证字段只能识别校准过的模式；缺少独立模型时将物理传播与时序签核单列。
4. 用[原生检查器](../../../docs/stage-196-inspect.md#只有镜像和器件目录如何读出真值)从完整实际文件读回显式配置并与原始属性和独立预期对账。补做普通 RTL 推断对照，区分逻辑边沿与具体物理极性。历史 [YADAN 输入](../tddata/boards.md)另按实际选用的模式检查确定的字段；未用、未赋值或未标定的极性不计匹配。
5. [OpenROAD #11751 与后续修正](../../../docs/studies/pir-regressions.md)提醒要分别判定两种边沿及条件弧，不能把漏端点算作通过。故障包括丢失有效沿、错极性、同组两个寄存器错位、遗漏一个位置、改坏末帧校验，均需检出后恢复。按独立事件序列判定停钟期间的异步动作、同步沿、反向使能与保持；仅验证控制语义，不拿行为方程覆盖缺失的物理模型。

### 第一稿：只有时钟脚还不够

`b4778b87` 的四份原稿均成功退出，`RTCLK-5079` 却显示时钟走了本地线，`TMST-7700` 报告两个严重约束问题。保留这份反例。按 SWUG105 2026.08 第 79–80 页和原板级 24 MHz 时钟，显式约束周期 41.666666 ns 并以 `set_clock_route_enforce` 请求专用网络。必须从实际布线后的全局资源与控制端连接区分专用和本地，不以命令执行或无告警代替实际到达。固定后再执行全部原计划，保留外部 I/O 预算未给出的缺口。

`ebede96b` 引入时钟约束后 TD 接受 41.666 ns，但 `set_clock_route_enforce {clk}` 用顶层输入名没有选到实际布线网。四份样本均须按日志、`#gclk` 和真实连接单独核实。改为 UG301 §3 的显式 `EG_LOGIC_BUFG`，保留主钟周期。若专线与本地路径均可复现，分别核验时延报告，不因专线用途假定路径更短。

### 单独变更后的预测

`92ccea09` 的校准控制中，每种单改在四片各仅翻转一位，已观察两类 SDF：Q 的有效沿和三个数据、使能检查随时钟极性；SR 在同步模式为 SETUPHOLD，在异步模式为 RECREM。训练原始属性码按 CLK/INV、SYNC/ASYNC、SR/INV、CE/INV、RESET/SET（0 号与 1 号分别记录）依次取二态。只取原位置的 24 个位置差，独立检查互斥和读回值。对八个未见位置，用相同位移对照原稿、六项变化、三项变化各两组、撤回，期望整段相对原稿的变化位数依次 0、6、3、3、0。必须先落盘这八处的预测，验证进程不能根据测试稿改变结果。专用缓冲器与引脚时钟输入在 PNL 合并后，实际后继出现在起始网而非逻辑 GCLK 输出网，应沿有序线路查到选中的 slice。

## 普通行为 RTL 的反向检查

在同一外接脚和显式 BUFG 下，用普通 always 块替换 slice，两个寄存器各接原数据，逻辑优先级为复位、使能、保持，不手动约束位置，不把物理参数写入 HDL。固定上升/下降沿与同步/异步四组，分别再反转 SR 和 CE，复位置位分别用 00 与 01，另检查 11。先核物理网表中寄存器的输入、Q 与时钟真实来源、所在片、复位映射及输出；若被焊盘吸收或使用额外逻辑，只报告实际结构，不与原 MI 直接连接模板混算。检查是否在物理片内部反相，保留未知极性、错模式及额外资源。对普通模式，独立验证程序显式对照 24MHz、CLK、CE、SR、Q 与门级网表及对照时间标注。

Xumi 使用普通源级时钟域和两个状态位，每个事件给定时钟、使能、复位、数据的实际电平。先在期望的有效沿建立初态，再使能写入、暂停、控制钟不动时复位并撤回。以 `--image` 原生读取六个控制位置后才构造时钟域参数和 Xumi 源，外部参考按原输入真值计算。四组复合稿至少有一个事件能区分六类单错；须按实际失败点和恢复判断。这些描述的解释能力与能否映射到当前寄存器模式分列。

`1401bfeb` 的默认行为首稿在逻辑上有两个寄存器，但 TD 报 `#reg=0`，a、b 两个输入垫中出现 IN_DFFMODE=FF 与实际 ipclk 弧。另按[前期对照](../../../docs/stage-197-tdram.md)关闭 `gate pack_seq_in_io`，以同样九份普通 RTL 对照，不删除原稿。只有占用 slice 且真实控制属性与接线可恢复时才与本轮字段比较。

首版事件回放 `bada8288` 已核完 40 份完整镜像的控制字段，但构造的 Xumi 源声明时钟域后没有给普通数据端口加域，首次故障停在 `E_DOMAIN`，不能算正确检出。为使能、二位输入和二位输出明确加上 `@ctr`，原事件预期保持不变。

## 额外对照：不接收 CE 或 SR 时是否保持信号连接

[历史工程](evidence/c90c7f6e/report.json)中有 948 项不在六类校准范围，既有未声明也有常量选项。另在相同实体和专用路径下仅将 CEMUX 改为 1 或 SRMUX 改为 0，检查原 CE、SR 仍有实际接线且两次变更的字段能与原极性区分。若门级或布线改变不能算作同址位差。每片的 CE 常开和 SR 常关分别在 x1y56 校准，选择在 x3y54 的同一位置联合应用两项再检验，不按历史真实工程修改位址。若能外推，按各字段原值组合从同一批工程读回 CE/INV/1、SR/INV/0 三种，复核原始全部已声明内容，并单列未声明数量。

`f9d50f65` 单改常量后仍有实际 CE 与 SR 的门级和 PNL 接线，SDF 却去掉相应输入段和建立保持弧。M 的 CEMUX=1 改三位，L 改两位，其中一位也是 CE 反相位；SRMUX=0 均改两位。预期联合变化若不交叠则 M 为 5 位，L 为 4 位。用原 x1y56 到 x3y54 的平移和各自的完整变化集合，不再用一位推断是否为输入反相。跨位置核对失败时保留首差，不能把单个位值匹配当作已恢复完整选择码。

`04a8755e` 未通过常量联合预测。先前观察到 M 的单换 3 和 2 位，另处联合却只变 4 位；L 从数量看为 2 + 2 = 4，却有 2 个位置不同。保留此失败。新增 x1y56 的联合稿和 x3y54 的两个单换稿，判定是同址联合失效，还是不同位置额外关联了别的字段。只在两处各自三种变化同时一致且随坐标移动的位置上建立局部码；额外变化逐一报告，不推断位义。另在 x38y4 的四片按原程序三次单独与联合改稿，局部码的位置与极性必须相符，另验超出局部码位置的实际变化数，不能当作全帧预测通过。所有工程历史检验仅在该步骤之后进行。

`217761e7` 在 x38y4 四个位置均命中三组变化，但同一规则读回历史样本时 690 个有声明的 CE、SR 选择中 54 个与预测不符。对四片而言，有些随常量切换改变的位不一定只由反相及常量选择决定，可能也与入口切换有关；三处交集不足以判定因果。

另在同一 x1y56 交换 c、d 的约束 P4 与 P5，明确要求真正改变物理来源，并核对完整 PNL。各跑原稿、CE 常开、SR 常关与两者同时选择。保留先前预测，不用历史样本拟合更短码。如果只换输入脚就能破坏原假设，记录哪一类变化，不能据删去相反证据后剩下的位推断完整码。

## 受控复跑

[实测说明及未解决的反例](../../../docs/stage-194-eg4-clock.md)。只在获准的本机离线对照中，按 [TD 采集条件](../tddata/README.md#离线复跑)提供 TD_ROOT、TD_LICENSE_DIR。KIT 为 [Actions 53226184791](https://github.com/DreamZora/xumi/actions/runs/53226184791) 的 `pir-linux-x86_64`（`82d32371`）。PRIVATE 是新的私有目录。使用既有归档：

- ORIGINAL 下保留 `package/inventory`、`labels`、`train-7e3453f5`、`pilot-eede0e55`、`others-eede0e55`，依次对应[封装、行标签](../tddata/README.md)、[五对位移](../tddata/sites.md)、[历史 PNL](../tddata/boards.md)两组。若按这些文档在新目录复跑，分别将相同命令输出到上述相对路径；不要改名或覆盖任何历史文件。
- HISTORY 只指向原始 `20270101-066b90fb`，FIELDS 只指向[十组逻辑表校准](../tdhalves/README.md)的 `prepared/fields.json`。训练和跨址验证不需要 HISTORY；历史样本缺失时不能用新图替代。
- 四片未约束与约束端口两组原始反例，分别在采集修订 `b4778b87`、`ebede96b` 以 `first` 命令在独立输出目录重演。主组采集为 `92ccea09`，普通 RTL 为 `1401bfeb`、`2aa28e6f`。以下为现行统一入口，分组的验收结果另存：

```bash
set -eu
umask 077
mkdir "$PRIVATE"
collect() {
    taskset -c 3 python3 -B -m experiments.stage197.tdclock --group "$1" \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --out "$PRIVATE/$1"
}
compare() {
    taskset -c 3 python3 -B -m experiments.stage197.tdclock.compare "$@"
}
origin=(--original "$ORIGINAL" --fields "$FIELDS")
collect first
collect train
compare train "${origin[@]}" --first "$PRIVATE/first" --train "$PRIVATE/train" --out "$PRIVATE/plan"
collect test
compare verify --kit "$KIT" --test "$PRIVATE/test" \
    --prediction "$PRIVATE/plan/prediction.json" --out "$PRIVATE/observed"
collect behavior
collect unpacked
boards=("${origin[@]}" --controls "$PRIVATE/plan/training.json" --history "$HISTORY")
compare inferred "${boards[@]}" --behavior "$PRIVATE/behavior" --unpacked "$PRIVATE/unpacked" \
    --out "$PRIVATE/inferred"
for g in constant both complete third; do collect "$g"; done
compare constant "${boards[@]}" --first "$PRIVATE/first" --constant "$PRIVATE/constant" \
    --both "$PRIVATE/both" --complete "$PRIVATE/complete" --third "$PRIVATE/third" \
    --test "$PRIVATE/test" --out "$PRIVATE/combined" || {
    echo "Inspect combined/report.json: the archived full-selector comparison failed."
    exit 1
}
```

`constant` 在这批原件上会如实返回 1。核对[原失败](evidence/217761e7/report.json)和私有 `combined/read.log` 后，另运行以下命令，用已生成的两址交集模型检查改脚。该结果不消除历史反例：

```bash
collect cross
compare cross --first "$PRIVATE/first" --cross "$PRIVATE/cross" \
    --codes "$PRIVATE/combined/constants.json" --controls "$PRIVATE/plan/training.json" \
    --out "$PRIVATE/crossed"
```

`plan/training.json` 的键为 z 序号，值按 CLKMUX、SRMODE、SRMUX、CEMUX、REG0_REGSET、REG1_REGSET 顺序保存六对「主帧负载 MSB 位号、原稿位值」。原稿分别 CLK、SYNC、SR、CE、RESET、RESET，单独翻转分别为 INV、ASYNC、INV、INV、SET、SET。`plan/prediction.json` 按 `x…y…z…` 保存其他位置。`combined/constants.json` 是额外试验，不能用单独的极性位判断是否选常量。所有这些文件只留本机。验收汇总不含实际位置到位号的映射。

## 54 个不符项是否真是片内控制？

二态反相位已能核对历史中信号控制项。常量变化增加的其他位置可能是同一逻辑块内共享的选择或外部接入，不能因为与反相位一起变动就归入同一片。先用原 12 份真实工程的位址做**交叉归属核对**，不再增加独立成绩。

1. 将每片 CE、SR 的直接/反相字段与[同一位置的其余真值、控制位](../../../docs/stage-194-eg4-clock.md)对账；按逻辑块内 4 个位置保留所有候选的重叠关系。只报告总数和触发实例数，不公开位置表。测试遗漏直接反相位、混同两个位置、缺失命名端点。
2. 另从 PNL 取送到实际 `ce`、`sr` 脚的最后一条连接，同一瓦片的控制来源按相同名字分组。若多个内部入口可到同一脚，比较同一片、同极性、同控制值在不同入口的码型；缺接线和片内常量另列。把直接 CE 中 47 个异常、SR 直连及反向的 7 个异常逐个分类，若仅按逻辑极性无法解释则保留反例。目标是辨别哪些选择与物理接入一起变化，不能凭统计相关直接授权配置位。
3. 若存在一致关联，独立验证须另用未参与改判的实际工程与布线，先固定公式、漏项处理和拒绝条件。不得把第 2 步的分类当作独立验证。

### 首差：同名的上游导线也必须保留所在格

[首次诊断](evidence/df5f4683/report.json)以每片内的四个位置、控制选择、来源导体局部名分组，72 组中 3 组的 9 项仍有矛盾。有一对实例使用名称相同的上游，但第一处源和宿在同一格、第二处相隔一行。将名称、方向、源到宿的**相对位移**作为共同条件。前 12 个工程的 54 处异常都在 M。对它们拟合局部规则，不作为独立通过。

冻结下列预测，以另 24 个原始工程的保留布线来检验。即手写灯及导出灯各在 area、runtime、timing 的三个种子，导出串口在该三种预设的种子 7、41。此前未见这些工程的 PNL。按相同采集和逐帧核对方法，不重新计算先前 12 稿的参考。在 M 上：
- CE 从同格的 local2 或 local4 输入时，原来的直接极性不变，但在二态字段之外的两位里，与本次训练相同的一位翻转。
- CE 或 SR 从同格 e2mid3 或下游格比源格高一行的 n2mid3 接入时，另一位翻转；前一列的 e2mid3 和同一行的 n2mid3 不归入该情况。其余已经观察的入口保持原码。核对具体位置而非只计位数，第二个 M 的极性字段顺序与第一个不同。
- 其他事件均先按原规则核对，新的物理入口单列。只给 z 位置、控制属性及 PNL 接入关系，预测在读取验证位值前完成。统计错误恢复数、新错与未识别码；未达到全覆盖不得将规则作为整个器件的数据。丢失坐标的对照、原来的 54 项、错输入及恢复都要留存。

### 第二批新入口与独立复验

[`50d3c5a3`](evidence/50d3c5a3/report.json) 的位移模型修正了 12 份原稿的全部 54 个偏差；24 份新布线的 1,044 项中，旧模型错 73 项，修正 48 项。首次出现的 34 个入口样本中仍有 25 个不符：M.SR 的 n2end3 同格来源占 21 个，L.CE 的 e2mid4 同格来源占 4 个。两类各需再翻一个扩展位置。它们的极性位都正确。旧稿和新稿都不再算保留样本。

新增 18 份不同种子、先前未见的 TD 接线：以同一 `066b90fb` 的灯和串口为输入，固定 area、runtime 和 timing 三种预设，分别用种子 2、3。预先按上述两类位置修正；其他已见路径保持原规则。对于此前未见的入口，一律记为未知，另记按当前规则预测的首差，不能把碰巧相同的未知入口算作确证。新增的两类必须各有覆盖，若无则另行预登记不同输入。要求仍按原位置核对 36 份旧镜像和相应 PNL，另外 18 份用本次新镜像、保留同步链和时序输入，不将它们混入 197 计时。漏相对坐标、去掉两个新入口、故意错误的翻转和恢复均须有反例。

### 按上游导线的物理方向分组

[`4844dc18`](evidence/4844dc18/report.json) 新两类在 18 份复核中分别命中 20 和 2 项，另外出现未见入口 15 次，其中 2 次与原有编码不符。它们都是使能脚，分别来自 M 的 n2end3 和 L 的 n2end4。与 M 的复位脚相比，同格 n2end 与 e2mid 可能选择了同一类接入。将此规律改成**按物理导体类型与相对来源**判断，在 M 与 L、两种控制上共用。n2mid 跨一行仍采用先前的位移条件，原先的 M 片 local2、local4 规则不变。只验证观测到的控制相关位，不把这些位说成完整开关编码。已有 54 份均为回归。

- 使用同样的串口设计和四种预设，独立选择种子 4、5、6、8、9、10 共 24 份。未见过的位置与接入类别单列，所有入口都要尝试按统一关系预测；即使碰巧相符，也不得宣称新的开关已确认。该轮专查新出现的同格 n2end→CE，M、L 各自必须至少一次。若覆盖不足则另查支持这些接入的电路。不要求其他错误方向的条件反推现有设计，程序必须检出按旧取值读取的坏例。
- 同时从 Xumi 对新 24 份普通文件的原生读回核对这些字段，检查任意一个已知位错误都不能静默复制。以先前主帧解析器、独立声明与原始传输交叉验证。Xumi 不读 PNL 或期待值。新样本只验证位置规律，不转入计时。区分实际 CE/SR 逻辑功能、已知反相和控制来源相关位置。

### 复核位置相关选择

沿用上文 `boards`、`compare`、原始工程和私有控制目录。KIT2 是 [Actions 53230644447](https://github.com/DreamZora/xumi/actions/runs/53230644447) 的 `pir-linux-x86_64`。以下只在授权本机运行：

```bash
for group in reserve fresh serial; do
    taskset -c 12 python3 -B -m experiments.stage197.tddata.boards --history "$HISTORY" \
        --td-root "$TD_ROOT" --license-dir "$TD_LICENSE_DIR" --group "$group" --out "$PRIVATE/$group"
done
compare serial "${boards[@]}" --codes "$PRIVATE/combined/constants.json" \
    --reserve "$PRIVATE/reserve" --fresh "$PRIVATE/fresh" \
    --serial "$PRIVATE/serial" --kit "$KIT2" --out "$PRIVATE/checked"
```

原 `constant` 的失败与 `combined/constants.json` 均须保留，不能称为该命令已通过。位置规则依次见 [12 份诊断](evidence/df5f4683/report.json)、[首批 24 份外推](evidence/50d3c5a3/report.json)、[18 份新种子](evidence/4844dc18/report.json)和[末批 24 份串口](evidence/1b815b27/report.json)。最后一组另有 [Xumi 实际读回](evidence/1b815b27/native.json)。漏项和未见类别见[实测解释](../../../docs/stage-194-eg4-clock.md#54-处误差来自哪里)。
