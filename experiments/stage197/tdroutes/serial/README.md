# 串口监视器：从数据脚逆查完整支路

2027-01-02 UTC，起点 `51141853c`。冻结 [yadan_monitor.xum](../../../stage194/eg4/yadan_monitor.xum) 在 TD 上的 timing-23 真实接线。原导出程序 `4bfa49e7`，本次原生程序 [`b8f04b7f`](https://github.com/DreamZora/xumi/actions/runs/53313691404)。在[原始 54 份](../coverage.md)和[新增来源训练 108 份](../divider/README.md)中没有该种子。它属于原来 72 份复核及后续研究用过的工程，**不是盲测**。本次只用前 54 份校准得到的 1,042 个逻辑区位置和原有来源，不使用含该稿的 340 个扩展码或后续位表。先按校准和接线建立投影，冻结后在另一进程对照目标传输。不得据此传输拟合未知选源。

- 统计所有真实接收端，按实际接收脚而不是按网络名称区分时钟。保留寄存器出口、组合输出、外部与控制、常量在不同组的覆盖和缺口。只接受从实际驱动到物理接收脚同一网络的完整路径，复核逐点有向边、平行边、同码、借表、支路共享、配置地址和占用。共用段只计一次，不以完整分支代替整网。
- 建立普通数据网络的局部器件图，以网源及接收端的实际导体为观测边界，不代替外部焊盘或寄存器行为。一次原生交付应同时覆盖多根实际线路和分支，改动、断开必要选择及撤回均用同一编制包。原生生产只能挂载数据、引脚、独立投影电路和 Xumi，不挂 Python、工程树或目标镜像。
- 独立读取原生与 TD 实际 1,259 帧，核对全部已声明选择位的 0/1、逐分支根、每个输出实际绑定和已用路径。按[开关身份、直通占位、分叉撤回](../../../../docs/studies/pir-regressions.md)核查同码异源、错误分支、合法校验下错误选择和撤回。保留没有接通的首个缺口、旧结果和异常。未核对全芯片、时延或电气条件，不上板。只在已获准的主机离线检查，不公布厂商原件、位表、位置图或原始接线。

## 复跑与读回

同机 `ARCHIVE` 以[原始归档](../divider/README.md)为根，按原[时钟灯/串口组](../../tddata/boards.py)重放校准，串口目的稿固定为 `tddata/special-28e455b1/yadan_monitor/timing-23` 的接线、采集信息和独立传输。程序取 Actions 53313691404 的 Linux 包，放在 `eg4-53313691404`。原件和所有产物只保存在受控目录。需要 Python 3.11+、bubblewrap 和 Bash，输出目录不得已存在。

```bash
p="$ARCHIVE/tdcarry"
serial=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial --archive "$ARCHIVE")
"${serial[@]}" --out "$p/serial-prepare-2" prepare
"${serial[@]}" --out "$p/serial-native-1" produce --prepared "$p/serial-prepare-2"
"${serial[@]}" --out "$p/serial-verify-1" verify --production "$p/serial-native-1"
```

生产固定在核 3，核对时可以用核 6，不报告性能。第一步枚举所有非时钟接收脚，输出逐脚未决项、器件与两个观测用 Xumi 输入；每个输入端口对应一个实际物理出口，每个输出观察一个实际接收脚。第二步仅用原生程序编制器件和选路；`cut` 禁止共享干线下一个必经开关，`prune` 改为真的删除该接收脚。第三步独立复建地址、实际来源和借表内容，先读取两套字节，再查原生布局和逻辑网。删叶后只用原始 TD 帧检查保留的选择，另验原生差分与删除选择精确对应。初次装载训练入口缺少动作参数，校准进程启动前即停止，显式传入动作后按原范围执行。

## 扩展来源时把本次目标排除

第一轮 181 个未接通端点中有 111 个首先缺来源。沿用原来 108 份训练提案，按[原候选规则](../divider/learn.py)重新核对另 71 份，显式去掉串口 timing-23，禁止使用旧 72 份合并的来源码表。两组布局与早期 54 份有不同的种子与策略组合；按原有两处、两份复现和全组一致的门槛。原址范围、未知或不唯一即拒绝、逐位读回、共享支路撤回和全部端点分母保持。先冻结扩展、再检查每个原接法与新增或退回。不能把错误待测码补入或因为新增歧义降低门槛。

训练输入为原 `routing-train-1/data/candidate.json`，从[原训练流程](../divider/README.md#两批归档交叉检查与原生生成)的第一批获得。第二批只挂载另 71 份，不挂目标接线或镜像。保持首轮其余输入和故障：

```bash
"${serial[@]}" --out "$p/serial-review-1" review --candidate "$p/routing-train-1"
"${serial[@]}" --out "$p/serial-prepare-3" prepare --review "$p/serial-review-1"
"${serial[@]}" --out "$p/serial-native-2" produce --prepared "$p/serial-prepare-3"
"${serial[@]}" --out "$p/serial-verify-2" verify --production "$p/serial-native-2" --review "$p/serial-review-1"
```

## 消除由等价拼写引起的退回

以 `cfc509f2f` 的 323 个新增来源为准，保留全部选码，只对同一码的**整组**拼写判断可否还原到同一个物理前驱。与[分频器等价类](../alias/README.md)的组别不同：这里原 54、训练 108、排除目标后的 71 份分别验证，不改旧见证报告及其组数。每个拼写必须在三组中独立见过，在这个实际位置恰有一个可能的物理前驱，与目标网导体相同，且不得有平行重复。若拼写本身是物理节点，还要核实直接有向边。借表、零码、边界和缺来源不能借用此方法。检查撤回某个等价类后是否拒绝、入边重排与前驱重复的不同结论、重新接回原来撤退的接脚以及尚未恢复的原因。

使用同一份 `serial-review-1` 排除目标后的码表，另挂载三批已有接线，先不读目标镜像。重排每个物理入边时仍须得到同一个来源；删除一处实用证明或重复一个前驱则必须拒绝。

```bash
sources=(--review "$p/serial-review-1" --aliases)
"${serial[@]}" --out "$p/serial-prepare-4" prepare "${sources[@]}"
"${serial[@]}" --out "$p/serial-native-3" produce --prepared "$p/serial-prepare-4"
"${serial[@]}" --out "$p/serial-verify-3" verify --production "$p/serial-native-3" "${sources[@]}"
```

[逐组结果和剩余缺口](../../../../docs/stage-194-eg4-serial-routes.md)。`coverage.visits` 对各分支沿路计次，`coverage.switches` 按物理目的去重。`cases` 是实际交付值，删去接收脚仅观察保留范围与原稿的同时相容，不是另一次厂家改稿。

## 联合扩展的只读接线底账

以 `7cc9c09f0` 的 280 个端点为对照。先在不挂目标镜像的离线环境固定全部 413 + 47 个接收脚，按实际网记录每一个既有和缺失的开关。时钟按首个实际出发导体、所有沿途导体和最终的输入脚核对，包括输出垫。只有全部环节都能确定，才允许从同一源追到接收端并写入原生图；不得把多个同码来源、全零选择、无已知控制值或共享位直接当作直通。

底账和补充选择只在受控目录读写。完整性和故障按原 280 个接收脚与增量分组独立检查；补入选择后再确认物理前驱唯一性、分支同源、容量和全部 0/1。支持实测有值的选源及经独立核实的恒连，不凭初始图猜测。观察电极不代表封装已通，接入一段不能宣称整根线或全片已通。

### 在授权主机读取逐脚清单

```bash
"${serial[@]}" --out "$p/serial-inventory-1" inventory --review "$p/serial-review-1"
```

`data/ledger.json` 是私有的 `schema:1` 接口，不含目标镜像、参考码或位值。解析 `rows`，每行 `id` 为实际输入脚，`net` 为所属网，`sink` 为接收脚前的导体，`root` 为实际驱动出口。每个 `steps` 记录按叶到根方向列出 `dst`、`src`、`alias`（报告拼写）、`status` 和 `owner`；导体名只将位置后的第一个点换成下划线。时钟额外记录 `polarity`。同一个目的在同网各分支上重复出现，应按目的去重。`src=null` 表示无法唯一定位，路径至此中断；不允许把缺失上游当成已接通。`complete` 只表示此前的 280 个端点。角色按实际物理接收脚判断，不按导体名称的前缀判断。

- `ordinary` 负责逻辑区普通缺来源，`control` 负责使能、复位主干与常量，`clock` 负责全部真实时钟脚。共用的主干以控制路径优先。
- `pad` 负责垫端和关联的两个平行入口，`boundary` 负责其它边缘和缺字段。`union` 复核底账中两组平行入口、特殊同码和全零码。
- 复查时按物理前驱和码值实际确定，不能根据 `owner` 的标记改变有效性。特别是 `owner=null` 只是已经可以判断的片段；若所在支路尚缺另一段，不得将此片段单独计作端到端成功。

各追加文件使用 `{"links": {目的: {"src": 实际前驱, "positions": [绝对位址, …], "writes": [[绝对位址, 0或1], …], "codes": [[0或1, …], …]}}}`；所有码按 `positions` 的同一顺序列出，选中码必须在候选中恰好出现一次。受限固定接法另用 `{"src": 实际前驱, "fixed": true}`，须有独立复查。与垫绑定的额外设置按 `pads` 中的输入出口或终端列出 `[[绝对位址, 0或1], …]`，不代替接线。共享设置只声明在共用接点上，不能按分支重复算。

### 平行边、折返和全零选码的独立核验

固定 `ed471555b` 的目标与缺口。只用有向图和接线先补跟踪到两处垫前平行边之后，保留实际重复次数。主图中只有在两种物理拼写通过各自独立控制、不同来源负例和实测选择码核对后，才能把指定拼写的平行弧记为可用，不能按拓扑把它们合并。当两个接脚在物理边之前仍有未核实的段，逐段列出。

- 原来四个未决入口中，一个来自下游折返，先在排除目标的 54 + 108 + 71 个布局查相同位置全部使用记录和逐段实际前驱，查相同码的其它拼写在这个位置是否可能接入。若不能唯一指向相同导体，不据频次放行。
- 一个 E5 入口的原字段是全零。按[既有接地核查](../tieoffs/e7/README.md)重新查所缺位，只分析非目标组原件。以前两组确定位置，第三组重查同来源、闲置以及其它来源，保留所有旧址。只采用空闲已见稳定且实际选中能与闲置和其它来源明确区分的配置；不同非目标位置需有重复，不从待验稿补位。确需单网对照时先检查真实电极、方向及其它网络未改动，只重载非目标工程。采用这些规则之后仍有不确定项，单列缺口。

### 复核 460 脚底账与新增位置

首版底账 `ed471555b` 在两条垫前驱重复的路径上停止。按相同命令另存 `serial-inventory-2`，只在所有平行边都出自同一导体时继续清点上游，要求保留实际平行边数量。二次底账的 `src` 改用逐点图中接地的实际名称，`alias` 保留原拼写。平行边须有 `parallel` 显式映射每一种实测拼写到其完整的选码，区分两种不同的编码；只取与报告的实际入口匹配的选项。时钟 112 处中 79 处直接核对有向边，19 处要求原坐标与重复限定坐标同时匹配，另 14 处为专用连接。固定接法仅限该物理子图和已有实测，不声称系统可在任意频率工作。

```bash
"${serial[@]}" --out "$p/serial-inventory-2" inventory --review "$p/serial-review-1"
"${serial[@]}" --out "$p/serial-probe-1" probe --review "$p/serial-review-1"
"${serial[@]}" --out "$p/serial-probe-2" probe --review "$p/serial-review-1" --candidate "$p/serial-probe-1"

rx=(taskset -c 6 python3 -B -m experiments.stage197.tdroutes.serial.reflected \
    --archive "$ARCHIVE" --review "$p/serial-review-1")
"${rx[@]}" --out "$p/serial-reflect-1"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
  --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" \
  --inputs "$p/serial-reflect-1/data" --out "$p/serial-reflect-td-1"
"${rx[@]}" --out "$p/serial-reflect-2" --vendor "$p/serial-reflect-td-1"
```

E5 采用原 54 和 108 份布局发现新位置，另 71 份复核。折返使用另一组目标以外的三个监视器样本（timing-1、6、18），同网同前驱只改一项出口拼写；另由已知码的相同组、实际方向与接收端及全部主帧确认，没有扩大到其它出口。复跑涉及 TD 仅限另行授权的上述三个重载。

```bash
inputs=(--review "$p/serial-review-1" --aliases
        --extra "$p/serial-probe-2/data/extra.json"
        --extra "$p/serial-boundary-all-2/data/links.json"
        --extra "$p/serial-source-verify-2/data/links.json"
        --extra "$p/serial-clocks-analyze-2/data/links.json"
        --extra "$ARCHIVE/tdpads/serial-extra-1/data/selected.json"
        --extra "$p/serial-reflect-2/data/extra.json"
        --extra "$p/serial-control-model-1/data/links.json")
"${serial[@]}" --out "$p/serial-integrate-4" prepare "${inputs[@]}"
"${serial[@]}" --out "$p/serial-integrated-native-4" produce --prepared "$p/serial-integrate-4"
"${serial[@]}" --out "$p/serial-integrated-check-4" verify --production "$p/serial-integrated-native-4" "${inputs[@]}"
```

`coverage` 仍是原 280 个接收脚的结果，`integrated` 为对应增量后的**完整支路**；`pending.json` 只在受控目录保存。与最初的接线数据窗口相同，主钟与复位也按真实导体建图，但程序仅以观测电极的输入/输出检查传输；唯一接地由真值固定为 0 的站点驱动。配置位附在实际接线或已接入的垫上。遇未接通前的孤立片段不得提前挂载相邻选择。

### 首轮联合记录

同机原生 `b8f04b7f`，核验程序 `65b652449`。[第一次清点](evidence/ed471555b/inventory.json)中两处重复前驱挡住上游；[第二次清点](evidence/65b652449/inventory.json)保留重复次数，另外查出两处上游选择。E5 [训练](evidence/65b652449/train.json)和[复核](evidence/65b652449/review.json)按 162 + 71 布局分组，原五位全零的选择补至 17 位后有两位置一。十个非目标样本来自不同物理位置，未见闲置及其它来源同码。RX 的折返[三稿保持原帧](evidence/65b652449/reflected.json)，并按各自所在位置确认唯一前驱。

| 联合结果 | 已通非时钟脚 | 时钟 | 覆盖网 | 核对位 |
| --- | ---: | ---: | ---: | ---: |
| [首批](evidence/65b652449/partial.json) | 317 | 47 | 99 | 8,140 |
| [增加来源、垫和折返](evidence/65b652449/with-pads.json) | 339 | 47 | 104 | 8,735 |
| [增补控制与边界](evidence/65b652449/report.json) | 412 | 47 | 108 | 9,764 |

最初两份在完整命令中改用 `serial-boundary-right-1`，不挂接 `serial-control-model-1`。第一份再改用 `serial-source-partial-1`、`tdpads/serial-codebook-1` 且不挂 `serial-reflect-2`。实际原生数据读取与相应 TD 位全部一致。另核对 170 个增量字段的错码和重复码、4 组垫设置、38 个借表、33 个同码证明以及[切断与恢复](evidence/65b652449/status.json)。其中 43 个限定接法不额外计入配置位。该批还有一个 A0 接脚未达完整判据。

## 全部接脚与后续配置投影

以 `fe768eada` 的 459 脚为基准。A0 的新候选若扩大同名已用位置的字段，须用 `upgrades` 另传完整的选项，包含原全部写位和实际驱动。对每一个输入逐对校验原字段的包含关系；不得以数量或地址相等代替取值相等。额外位和最后接法均须有不依赖目标的校准。若仍有未验证的同名入口，报告其范围。

只有 460 个真实输入同时接入后，才将已经独立核实的站点逻辑和状态配置加入另一个观察包。按 `sites` 的实际导线或 `functions` 的输入、输出和唯一站点键挂载，逐项审查已知位置与跨组写位，不能用覆盖范围重复承诺已知值。不改变原来任何站点坐标或接线。保留 460 脚版和扩展版，分别核对原生传输、厂家实测范围、改动和撤回。额外设置是固定端点带出的配置观察，不能代替 Xumi 对完整串口逻辑的综合、模式匹配、布局布线或匿名传输行为回放。

### 460 脚首版与逐输入迁移

将前述 `inputs` 中的 `serial-boundary-all-2` 换成 `serial-boundary-all-3`、`serial-source-verify-2` 换成 `serial-source-finish-1`、`serial-control-model-1` 换成 `serial-control-model-2`。另加入修订原接法的文件，核对各稿刚才生成的 459 脚参考。

```bash
inputs+=(--extra "$p/serial-source-finish-1/data/upgrade.json")
"${serial[@]}" --out "$p/serial-integrate-5" prepare "${inputs[@]}"
"${serial[@]}" --out "$p/serial-integrated-native-5" produce --prepared "$p/serial-integrate-5"
"${serial[@]}" --out "$p/serial-integrated-check-5" verify --production "$p/serial-integrated-native-5" \
  --previous "$p/serial-integrated-native-4" "${inputs[@]}"
```

按每个物理前驱与目的、实际经过的开关和相关写位对照 `prior`。这批首次把 460 条路径全部接入同一图。与另一组站点证据交叉时发现 E5 候选与逻辑模式重叠，故这份配置窗口只作为原始读回保留，不能把重叠部分算作独立路由位。

### 将已知模式设置从 E5 中排除

用另一组已有单项校准的实际位置核对 E5 的所有字段，参照[片内控制](../../tdcarry/modes/README.md)。三处各排除 6 位，剩余 11 位仍须能区分实际来源，且新增候选中该值必须唯一。只允许移除相应的零位、原来每一条连接与所有其它写位不变，逐稿核对。

```bash
inputs+=(--modes "$p/modes-cal-2/data/controls.json")
"${serial[@]}" --out "$p/serial-integrate-6" prepare "${inputs[@]}"
"${serial[@]}" --out "$p/serial-integrated-native-6" produce --prepared "$p/serial-integrate-6"
"${serial[@]}" --out "$p/serial-integrated-check-6" verify --production "$p/serial-integrated-native-6" \
  --previous "$p/serial-integrated-native-5" "${inputs[@]}"
```

### 加入实际函数与状态相关配置

使用 460 脚版 `inputs`（含 `--modes`）。另输入同一工程的 `functions.json`（`schema=1`、`target=yadan_monitor/timing-23`，各项给出 `inputs`、`output`、`truth`、`writes`、类别与取数方向）和 `extra.json`（`sites` 按物理 Q 出口列出写位）。函数若有实际组合出口则挂在该出口；没有外出组合导线时，由已核实同位置、同通道的寄存器出口承载。以站点坐标和通道核对共享位，不以相同逻辑信号替代不同的实际脚。各站点承载的是经确认的配置，不改变原来逐分支观测的输入或输出角色。

```bash
inputs+=(--functions "$p/serial-logic-plan-1/data/functions.json"
         --registers "$p/serial-state-2/data/extra.json")
"${serial[@]}" --out "$p/serial-integrate-7" prepare "${inputs[@]}"
"${serial[@]}" --out "$p/serial-integrated-native-7" produce --prepared "$p/serial-integrate-7"
"${serial[@]}" --out "$p/serial-integrated-check-7" verify --production "$p/serial-integrated-native-7" \
  --previous "$p/serial-integrated-native-6" "${inputs[@]}"
```

独立读回时，片内电极可从实际接收脚位置和端口序号得到。对 `slice[z]`，A 至 E、MI、Q、F 和 FX 的通道为 `2*z+k`（`k` 是脚下标）；SR、CE 和时钟接收的分区号为 `z`，实际导体分别为同块的 `sr`、`ce_s` 和 `clk_s` 加该号。垫接收和外侧根需按对应的独立垫映射。不能把底账当作未知镜像的实际选路答卷。

## 追加实测的寄存器控制，怎样辨认漏写的零？

`855a6534f` 的 12,707 位版本作为原件。独立复查控制选项时，若新增写入恰为零，省零传输可能完全不变。使用同一保持角色和坐标的电极，对照实际原生包中站点、开关、物理占位及显式 `writes` 声明，核对新增位置的声明和字节两者。保留旧编制包与三份交付，要求它们在新增声明条件下确实失败，不能仅凭旧传输也读出零就当作新版本。对每个增加的零位故意去掉一次声明、翻转传输并修正帧校验，均需拒绝；所有旧位置逐项保留。

### 只为独立读取生成电极映射

用与折返试验相同的三个非目标工程复核四个封装脚和七个接触点。每个位置的方向、封装号和实际导体都必须一致。下列命令不挂载目标接线、目标镜像或任何内部网的选码。结果 `ports.json` 只含外部脚和接触点名到物理导体的映射，不含网名或任何驱动到接收脚的选择。

```bash
taskset -c 6 python3 -B -m experiments.stage197.tdroutes.serial.ports \
  --archive "$ARCHIVE" --out "$p/serial-port-map-1"
```

### 已有接线上的显式零位

以新的独立字典复查，补充的 SR 关闭位已经由一个实际的接线选择写零，不能累加到寄存器项。仍用原来两份原生交付，不重新生产。把上述数组中的 `serial-state-2` 换成 `serial-state-8` 的同一份设置，另传独立定位的共享位置。

```bash
"${serial[@]}" --out "$p/serial-integrated-check-9" verify --production "$p/serial-integrated-native-7" \
  --previous "$p/serial-integrated-native-6" --explicit \
  --shared "$p/serial-state-8/data/shared.json" "${inputs[@]}"
```

逐稿检查 2,939 个新增地址在实际器件声明中的归属和数值。分别清掉一项声明、改坏所在帧的一位并修复校验，未改记录沿用完整镜像已通过的核验。直接检查 SR 共享位置在全图恰有一个实际写入者；删声明而不改字节、改变字节而不改声明都须拒绝。首次复核错误地预期共享位由新接线提供，拒绝码实际来自原始校准。保留原件并按该实际接线使用的分支核对。

## 补足窗口外的实测设置

以 `855a6534f` 的 460 脚原生交付为基准，保留 12,707 个核对位置。新增的借表出口必须来自已占用的物理表，并且与原 16 行和其它选择不重叠；扩大已知选择时保留旧值，逐项复核新旧候选冲突。单独的器件级、未用脚要求与按实际使用触发的线网设置分开核实，不给未用脚虚构站点。只有验证过的增量可进入新包。若联合后仍有未解释的字节或置位，保留缺口，不用目标镜像补入。

### 单列 MI 的显式来源对照

原输入的选择位只能验证没有普通 MI 入线，不能借此区分隐含常一与悬空。以第七版 `serial-integrated-native-7` 为原件，在相同 460 个实际接收脚之外，另设一张能独立确认的物理表，经有证据的真实中间选择到该 MI 脚。分别生成明确写 1 和写 0 的真值表版本。异步按键不作为常一。原接线、源程序、目标布局和原有写入要求不变；不得拆掉旧网，不能靠按预期修补目标镜像通过。单独用厂家重载的变体验证全部原脚和新增路径，逐行翻转真值并修复帧校验，核对真实前驱、反向选择、禁用接法、原生撤回以及异稿全帧差分。变体不能算原稿识别成功。

### 追加十处已占用出口和一个扩展字段

使用配置投影的 `inputs`，将 `serial-state-2` 换成已核对的 `serial-state-8`，再加入：

```bash
inputs+=(--extra "$p/serial-boundary-exits-2/data/exits.json"
         --extra "$p/serial-boundary-mi-verify-1/data/extra.json")
"${serial[@]}" --out "$p/serial-integrate-8" prepare "${inputs[@]}"
"${serial[@]}" --out "$p/serial-integrated-native-8" produce --prepared "$p/serial-integrate-8"
"${serial[@]}" --out "$p/serial-integrated-check-10" verify --production "$p/serial-integrated-native-8" \
    --previous "$p/serial-integrated-native-7" "${inputs[@]}"
```

### 显式常量变体的独立交付

将 `inputs` 恢复到第七次主交付的设置（含 `--registers`，不加后续出口与扩展位）；`CASES` 指向独立表与导体的校准目录，`TD_CASES` 指向相应变体的独立 TD 重载。原图保持 460 个端点；变体必须另有一个独立常量表、真实输出、真实终端和方向正确的中间选择，字节对照要用各自的参考。用 `one`，另换 `zero` 和全新输出目录重跑低电平对照。

```bash
CASES="$p/serial-control-mi-explicit-1/data"
TD_CASES="$p/serial-control-mi-explicit-td-1"
constant=(--constant "$CASES/one.json")
"${serial[@]}" --out "$p/serial-explicit-1" prepare "${inputs[@]}" "${constant[@]}"
"${serial[@]}" --out "$p/serial-explicit-native-1" produce --prepared "$p/serial-explicit-1"
"${serial[@]}" --out "$p/serial-explicit-check-2" verify --production "$p/serial-explicit-native-1" \
    --previous "$p/serial-integrated-native-7" "${inputs[@]}" "${constant[@]}" \
    --variant "$TD_CASES/one/td/design.bit"
```

固定输出的真值和物理表的 16 个写入必须一致，表行须保持原生声明的物理位置顺序。先比较厂家原件和独立变体的完整主帧，只允许新表和新线出现变化，再检查实际原生镜像和交付图。首轮读回的局部变量遮盖了接线核对入口，保留出错记录，改名后使用同一份实际交付。

### 先对照新增开关，再检查全局要求与最后一个输出时钟分支

从前述第八次交付的 `inputs` 出发，每步继续使用同一原生程序。前两轮必须保留实际余差。最后一轮对原稿及撤回要求完整的 1,259 帧无差异；删叶稿的变化必须恰好是删除分支上的置一位。

```bash
round() {
    id=$1
    result=$2
    previous=$((id-1))
    "${serial[@]}" --out "$p/serial-integrate-$id" prepare "${inputs[@]}"
    "${serial[@]}" --out "$p/serial-integrated-native-$id" produce --prepared "$p/serial-integrate-$id"
    "${serial[@]}" --out "$p/serial-integrated-check-$result" verify "${inputs[@]}" \
      --production "$p/serial-integrated-native-$id" --previous "$p/serial-integrated-native-$previous"
}
inputs+=(--extra "$p/serial-residual-upgrade-1/private/upgrade.json")
round 9 11
inputs+=(--extra "$p/serial-source-augment-1/data/upgrade.json"
         --periphery "$p/serial-periphery-train-1/data/extra.json")
round 10 14
inputs+=(--shared-wire "$ARCHIVE/tdpads/serial-common-2/data/extra.json")
round 11 16
```

第十次交付特意把 124 个未用脚设置的初值全部置一，再由 `serial_board` 配置组显式清零。用主时钟焊盘为触发站点，保留设备和未用脚的资源身份。只在实际布点选中触发站点时把组成员计入。第一次检查漏看组成员而停止；第二次发现扩大字段后，检查器不再拒绝移除原来的同码证明。现逐项保留原先的唯一性与改码后的全字段判据，未改变原编制包。干线和输出垫分支的配置随实际使用该导体触发，不能把二者分别当作独立可选弧。最后一项配置只由输出垫时钟分支使用。

`214` 个增量目的与 `29` 个扩大字段有交集，`selected` 仅计不同目的。`fixed` 表示没有独立可验证的选码值且仅在本子图通过受限直连验证，不能以此推断器件固有的电气连接。
