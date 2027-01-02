# 将普通信号的已知选路接入分频灯

2027-01-02 UTC · 起点 `fc6c9786`，原生程序 [`10315696`](https://github.com/DreamZora/xumi/actions/runs/53271304150)。在[分频灯原始 936 位观察包](../../tdcarry/README.md)上，只换器件数据与板级限制。当前计数器、终值比较和复位方程保持不变。按[上游反例](../../../../docs/studies/pir-regressions.md)中 VPR 的开关身份与 FPGA Interchange #76 的共位冲突约束，不把同一端点的多个开关或共享字段当成独立自由度。

## 交付前判据

- 冻结[原 54 份校准](../coverage.md)得到的 946 位和更早 96 位，不从本次待测传输补码。训练已包含该工程，属于受控集成而非盲测。用原灯确认已知端点和连线，在逻辑区、同一网内逐步核对每个物理接收脚。站点内部、专线、未建模的支路或缺码接法单列，不能用默认零当作证据。
- 只把原出口到接收脚之间每一步都具有逐点有向邻接、明确前驱、独立可查选源值且不会与原 936 位或其他目的相撞的通路加入原生图；不能以固定写位代替实际布线。原有未覆盖连接留在原观察边界。逐项记录候选、遗漏及原因。尽可能提供可选前驱和分叉，实际命中以原生交付为准。报告的唯一性只相对于已登记的参照。原始传输、器件资料与具体地址均留在授权主机。
- 用同一编制包生成原稿、换时钟或初值、恢复。在独立进程里按实际镜像从目的反向解出来源与每个接收脚的驱动，不借用原生求解结果。核对同网分叉、实际出口与选择、全部已声明的路由字段、原 936 位和相对基线的全帧差分。经过另一条路径时分开计，不能将不同路的取值认作相同。复用[原两种状态回放](../../tdcarry/feedback.md)核对逻辑，分别检查全部计数和两种灯状态。
- 负例包括删掉必要接线、另给同码的前驱、改坏一处选择但保留合法帧校验、与原逻辑位冲突。撤回后恢复原字节。仅允许既有 TD 原件的本机隔离对照，不启动 TD 或触及硬件。没有重做 DRC、速度角或电气签核，不能下载。

## 在授权的 TD 对照主机复查

使用 Python 3.11+、bubblewrap、Bash。输入 ARCHIVE 是本机原始归档目录。使用已有用户报告和位移训练；命令不会安装或启动 TD。复跑需要按[单表采集](../../tddata/README.md)、[原 96 位](../separation.md)、[全网字段归属](../coverage.md)、[分频灯状态控制](../../tdclock/registers.md)和[前述分频灯原件](../../tdcarry/README.md)准备对应修订。校准原件名和映射见[显式挂载表](__main__.py)。缺原件不得以其他版本替代。对应程序是 Actions `53271304150` 的 `pir-linux-x86_64`；只把它用于许可范围内的同机核对。

```bash
p="$ARCHIVE/tdcarry"
run=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.divider --archive "$ARCHIVE")
"${run[@]}" --out "$p/routing-model" prepare
"${run[@]}" --out "$p/routing-native" produce --prepared "$p/routing-model"
"${run[@]}" --out "$p/routing-audit" compare --production "$p/routing-native"
```

第一步只读取已有校准和[原始整机接线](../../tdclock/systems.md)，输出的 `data/device.toml` 是一个适用于该观察窗口的独立声明，配合原灯的 `base.json`、`all.json` 和 `restore.json`。第二步的 `xumi` 不挂载工程树、校准、TD 或 Python，编制包后对同一份 `divider.xum` 交付。第三步用原报告和校准条件重新构造独立读回范围；先从两份传输反查，再打开原生单元与布局确认实际接线。分别看 `inventory.json`、`status.json` 和 `report.json`。不发布私有输入输出。

首轮路径要求 88 个接脚中的 57 处能追到出口、130 个不同的开关目标、1,307 个新增选路位。扫描初次未加载进位模式依赖的声明表，即在检查输入时拒绝，未读取目标镜像；改为仅解析 PNL 里的声明。没有跳过首段、空脚或进位抽头的检查。

## 逐点图缺边：是否在借用空闲子表？

2027-01-02 UTC · 基线 `7b539e29`。原灯有 13 处 `feedthroughs` 声明，首轮缺普通前驱的接收脚也有 13 个；两者不能按数量直接等同。只有当同一条网、站点、通道、输入、输出都与原接法逐项对应，并确实没有普通后继和其他解释时，才试接[之前的借表机制](../feedthrough.md)。每个实际借表都要占用独立容量并写入 16 行，A/B/C/D 的低位在前恒等模式应为 AAAA/CCCC/F0F0/FF00；不能用导通开关代替表值。行地址从既有校准位移获得，不能从原灯传输提取。

- 保留首轮所有端点及接线。继续追到出口，若另一段还缺字段、缺唯一有向邻接，保留对应缺口。对 13 处分别核对声明和实际表值，未纳入原生交付的不能计作原生表。
- 只更换器件数据，保留原 936 位、已接入的 1,307 位和上轮同样的三稿、全帧差分、故障与恢复条件。检查所有借表的占用、准确物理输入与 16 行真值。至少测一个同址占用冲突；给实际位翻转并重算校验，原行校验器仍需拒绝后再恢复。没有直接证据的邻接与配置留白。另检验上一轮未通过的多个前驱是否可以由物理网局部名称消歧，不能因某个来源碰巧使路径连通就采用。

### 复查带借表的版本

沿用上面的 `run`、`p` 与全部原件，在新目录中执行。须同时保留第一轮的普通端点。第三步先按原 13 个接法从实际 TD 传输读取表值，再核对原生包中连通部分的容量、输入轴和 16 个地址。额外的 `busy` 故障使同一张表被另一逻辑重复占用，须在交付前拒绝。

```bash
"${run[@]}" --out "$p/routing-pass-model" prepare --passes
"${run[@]}" --out "$p/routing-pass-native" produce --prepared "$p/routing-pass-model"
"${run[@]}" --out "$p/routing-pass-check" compare --passes --production "$p/routing-pass-native"
```

## 增补已知位址上的来源，不用原灯的取值

2027-01-02 UTC · 基线 `a0fc6574`。71 个端点均能反查，但另有 11 个端点的路径遇到未知来源。以 [`boards.py`](../../tddata/boards.py) 中既有的不同布局独立核对接法。这里只探索已登记的 1,042 个局部地址；不对其他位归属作新推断，不再用原灯图像拟合。涉及已测工程的历史样本，只计交叉验证，不能当作全新盲测。

- 第一批 108 份：SERIAL、SWITCHES、SELECTORS、BOUNDARY，种子 4、5、6、8…17。读取其中所有相同目的及相对来源的逻辑区记录。只要不同位置的同一来源出现冲突就停止使用新解释。新接法须在至少三个位置及至少两个工程文件中出现，不能靠重复运行同一处凑数。原有 54 份校准只提供已冻结的地址和已有来源编号。
- 先保存候选，再检查此前未用于本轮候选的 72 份：ROUTING、OWNERSHIP、SPECIAL，种子 18…23。同一接法至少在两份文件、两个位置复现才可接入，记录未验证、相反值、同码冲突。先核对照明与串口的原有接法，再检查所有新接法；不因新增的成功而忽略原有反例。调换实际值或翻转选源码中的一位，必须被校准核对器检出。两批目录相互隔离。
- 沿用 `10315696`，在原 71 端点的报告上逐一检查新接法是否使旧来源不再唯一。不能把同码强制拆成两个可用开关。仅在同网有唯一实际前驱、且完整路径能反查时，把新增接收脚接入原生图。原稿、全部片内换轨、恢复和拒绝条件保持；保留旧结果和实际分母变化。如新接法暴露歧义，须明确报告，只说明原有结果在旧校准范围有效，不能仍声称在扩大后的编码表中唯一。

### 两批归档交叉检查与原生生成

108 份与 72 份来自原[公开分组](../../tddata/boards.py)，程序只在断网区逐批挂载对应 PNL 和普通传输。不同时给出两批镜像；复查仅额外读取上一批的候选代码及文件名列表。按原设置用相同程序交付，不依赖额外的器件插件。

```bash
"${run[@]}" --out "$p/routing-train" learn
"${run[@]}" --out "$p/routing-check-codes" learn --candidate "$p/routing-train"
extended=(--passes --extended "$p/routing-check-codes")
"${run[@]}" --out "$p/routing-expanded" prepare "${extended[@]}"
"${run[@]}" --out "$p/routing-new" produce --prepared "$p/routing-expanded"
"${run[@]}" --out "$p/routing-final" compare "${extended[@]}" --production "$p/routing-new"
```

两份 `learn.json` 的 `contacts` 按目的出现次数计，`outcomes` 按接法计，`verified.bits` 按复查通过的所有出现位置乘以各自字段宽度计。只有 `data/extended.json` 中的交叉核实部分可以作为新选源码。最终的 `scope.expansion` 记录上一批接入的端点有多少保留、撤回和新增；与旧记录分开判定范围。

## 定向补齐六个缺来源的接收端

2027-01-02 UTC · 基线 `310d2fcd`，程序沿用 `10315696`。以上一轮 73 个端点、1,947 位数据路径为对照，只处理首个停止原因为 `unknown_source` 的六个接收端，不给另外的边界和同码缺口补值。遵守[拓扑和候选冲突反例](../../../../docs/studies/pir-regressions.md)和[异地已知接法](../separation.md)，先查是新来源、接法在其他位置的重现，还是仅在原图位置出现，不将“有路”与“已知控制值”混同。

- 先做接法清点。只读目标布线报告，反查六个接收脚的每段，记录不仅是首个缺口，还要查缺口之后有无新的问题。保持原 54 份训练和 108 + 72 份交叉复验不变，只取冻结的 1,042 位地址与来源映射，不得从分频灯本身或重载稿补取未知选源码。核对其他归档中的同一接法，报告文件数和不同物理位置数，若同一选择在不同位置取值相反就拒绝采用。
- 若原资料独立样本不足，则另用自有工程的等端点替代接线做定向对照。每次只改一网，保持驱动、接收、其他网和所有元件原样。有且仅有一条实有的相邻边或已有局部导体映射，不能让其他网占用同一位置。单独改回前一稿；只使用正常未压缩、非加密的报告与传输。向同一目的改进两条已知的不同来源时，应在其已登记位置看到对应取值。涉及未知接法的字段须在不同连接背景和至少两处非目标位置一致，再到另一独立位置复核。所有能使用的旧对照都要比，不能挑出一致的子集。若达不到上述条件，保留相应未验证项。
- 新接法必须在原图和 73 端点的所有已知编码中复查唯一性；来源不同但同码只列歧义。新接收脚需要完整通路，核对错误驱动、同址争用、传输校验正确的错误字段、撤回，以及同一程序下原稿、换轨、恢复三份的全部主帧差分、实际接脚和两态逻辑。归档脚本和统计，所有位址、设备位置表、用户 PNL 与 TD 原件均留本机。该项不是全片时序或实际启动验证。

### 还有三种长线起点没有位址

只读接线清点时，六个路径的第一处停止原因都是缺接法；继续向前追，其中三条另有一个未确定位址的长线起点。共遇到七种缺来源和三种缺位址，后者还涉及同码实验中一条路径的长线头，另列。七种未登记来源中只有两种在至少三个其他位置出现。不能把同址重复或同一码强制分开计为通过。

沿用[空闲反例](../coverage.md#只用原校准检查闲置时的反证)和原地址窗口另找三个长线头的独立位置。按原批次、第一扩展批次、第二扩展批次区分，排除原工程与同物理端点。不得使用原本 1,042 个局部地址、已有真值、时钟或寄存控制字段；候选需跨位置重现，在相应目标闲置的逻辑块上仍变化的候选不得归属。若以单网改道查长线头，限定物理有向图上端点相同、长度和方向可核对、没有资源占用的支路；仅改本条接线，不允许动其他网或逻辑。不按一处有值认定整条长线配置齐全。

追加交叉依赖：另两个同码分支在处置来源歧义之前还需一处南向二步线和一处南向六步线。按同一规则在其他工程查这两种接法，与原有六个端点另计；不碰它们下游的同码裁决。初次对全部地址逐点提取完整窗口超过原 180 秒预算。改为只在实际使用处提取窗口、再对全部候选地址检查每个未用位置。保留超时样本，不增大时间预算。

### 在获准环境复跑定向来源对照

保留 `p`、`ARCHIVE` 和 `run` 的原定义。以下为新的输出路径，已创建的试验目录不可复用。TD 重载需另有获准的本机安装目录、许可目录及独占执行时段。只交付原生的三个稿件时仍需使用先前留存的定向对照与扩展来源数据；新编制包本身不运行外部脚本。

```bash
probe=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.divider.probe --archive "$ARCHIVE")
"${probe[@]}" --out "$p/source-census" inventory
"${probe[@]}" --out "$p/source-offsite" inventory --measure
"${probe[@]}" --out "$p/source-alternatives" detours --observations "$p/source-offsite"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
    --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" \
    --inputs "$p/source-alternatives/data" --out "$p/source-reload"
"${probe[@]}" --out "$p/source-read" review --observations "$p/source-offsite" \
    --detours "$p/source-alternatives" --vendor "$p/source-reload"
choices=(--passes --extended "$p/routing-check-codes" --targeted "$p/source-read")
"${run[@]}" --out "$p/source-model" prepare "${choices[@]}"
"${run[@]}" --out "$p/source-native" produce --prepared "$p/source-model"
"${run[@]}" --out "$p/source-check" compare "${choices[@]}" --production "$p/source-native"
```

`source-census/inventory.json` 按非目标位置统计原七种缺接法。`source-offsite/inventory.json` 增加两个同码入口和四个长线接法，先后顺序见 [TAILS 与 HEADS](offsite.py)。233 份归档分别验全帧与文件校验后再按原地址和闲置情况统计。用 [detours.py](detours.py) 只改普通输入网络的中间段，按原有向图复核每个接脚和前驱。重载必须显式使用 [板卡原始引脚约束](../../tdclock/systems.py)，不可采用工作区的空 `top.adc`。候选来源的前两个位置与后续位置分别看 [review](measure.py) 的 `targets`，各型号的替代路径与恢复先核对完整接线、属性和恢复帧。普通端点的原接法和行身份再在 `source-check/report.json` 复核。

[合并接口](targeted.py)供本机实验在已执行 `gaps.install()` 和 `learn.extend(profiles)` 后调用 `targeted.install(profiles, locate)`，将 `source-read/data/targeted.json` 单独挂载到 `/targeted.json`。返回值统计所有已见来源，不是新增可用接法总数。三类长线头的 18 种观察只有四种为本次定向目标；保留另外 14 种只用于审查同码，不允许据此提供新的长线候选。
