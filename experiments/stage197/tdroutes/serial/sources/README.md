# 串口普通接线：独立补充来源

2027-01-02 UTC · 起点 `44ec21515`。沿用[串口监视器 timing-23 的 280 个已通端点](../../../../../docs/stage-194-eg4-serial-routes.md)。这是观察窗回归，不是新保留题。按[上游选择冲突与声明漏用反例](../../../../../docs/studies/pir-regressions.md)区分能读出一部分字段和能识别完整驱动。仅限联合清单中 `owner="ordinary"` 的逻辑区选择，不以同名线替代同一导体，其他控制脚、外围、边界及缺地址由各自实验复核。

- 从接线清单逐项去重，按相同目的、来源相对位置、当地出口拼写确认。前 54 个布局的 1,042 位加[排除本稿的 323 项扩展](../README.md#扩展来源时把本次目标排除)保持不变。另用 233 个非目标布局清点已知字段上的实际选源。绝不读取目标传输来计算来源；不挂载此前含目标的 340 项扩展或它的附加表。各列原接法与新接法及其不同位置、缺样、相反值、同码或全零观察。完整候选不删同码行，目标码必须可唯一认出且实际前驱与有向邻接相符。
- 需要在至少三处非目标物理位置、至少两份实际文件取得相同取值。第一批在已知地址上复查各处，保留第三处及之后的对照。样本不够时用自有非目标布局仅改一条网的有向连接，固定物理源和接收点、其他网络、站点、约束，检查实际接线导出和校验后的文件，撤回时恢复原全部主帧。若有相反值或重码不能推断接通。未使用字段不补零；不能把一个布局上成功当作可接任意器件。
- 保存独立选码后，另由联合入口用实际原生传输与 TD 原件核对新增来源、按网接入、故障与恢复。负例包括缺前驱、同值干扰和位值错误；只重算校验不能消除行为错误。原 280 个脚的复核与新增接法分开报告。与 TD 对照需已获授权、主机隔离、互斥运行；所有位置、选择表、工具输入和原生局部包均在私有目录。只提交程序及汇总，未确认电气、实板或物理时序。

## 观察范围和单网操作

`ordinary` 清单共有 53 个不同物理目的、51 种「拼写、来源相对位置、目的类型」组合，不把共用的前驱重复作样本。233 份非目标稿按原 54、108、71 份三组读取。以本次 53 处的目的坐标为禁区，其余位置实际出现至少三处的 30 种直接复核；8 种有两处、5 种有一处、8 种没有该拼写，故需 8 + 10 + 24 = 42 份定向接入。若某一种虽有三处但仅一份文件，则仍需另稿。

- 短线可能以同一导体上的中点或末端名写出。对同值拼写按[原先三组见证](../aliases.py)检查：在每组已取得的来源偏移和该位置可用入边的交集中都要恰好剩下目标物理导体。保留完整候选，不能把不同前驱按同值强制合并。若新增条目与前轮已选接法碰撞，应单列，保留原件和首差。
- 只改不含借表且信号端点完整的网，按逐点图上唯一有向边生成小范围改道。入口与所有外部网使用的任何位置都不能被借用。目标接法按原接收位置的同类引脚与导体偏移换到非目标工程。其余段使用直接或短线的实有出口；所有改动须由 TD 正常读回和核对。第一次规划误将同网的物理终端也当成外网已占，已被末端资源冲突检查拒绝。改为从保留集合里仅移除本次同网的原分支，仍要求同一网络包含每个原接收端且其他网络不变。

从已有授权的私有归档复验，不启动其他对照工具。先按[串口布局复查](../README.md)得到 `serial-review-1` 和 `serial-inventory-1`；原设备与报告命名见[既有的本机映射](../../divider/README.md)。所有新目录须未占用。

```bash
p="$ARCHIVE/tdcarry"
probe=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.sources --archive "$ARCHIVE")
"${probe[@]}" --out "$p/serial-source-archive" history
history=(--history "$p/serial-source-archive")
"${probe[@]}" --out "$p/serial-source-survey" survey "${history[@]}"
"${probe[@]}" --out "$p/serial-source-plans" detours "${history[@]}"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
    --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$p/serial-source-plans/data" \
    --out "$p/serial-source-vendor"
```

```bash
e5=(--e5 "$p/serial-probe-1")
"${probe[@]}" --out "$p/serial-source-baseline" review "${history[@]}" "${e5[@]}"
"${probe[@]}" --out "$p/serial-source-checked" review "${history[@]}" "${e5[@]}" \
    --plans "$p/serial-source-plans" --vendor "$p/serial-source-vendor"
```

`--e5` 用联合复核的 17 位表替换原有 5 位，原 5 位投影仍须逐项相符。每处先在原数据中核对已有字段，再从所有样本补齐候选码，含没有达到计数门槛的干扰项；新增接法必须唯一。审计文件逐项保留记录，`data/links.json` 只交已确认接法。单网改道时物理图中存在同网另一个分支可以驱动该目的，不能取最先出现者；仍须三组独立出口见证各自收窄到同一物理来源。

## 不同来源误用同码

原 233 份非目标档中，A0 的已知 10 位把相距两个位置的北向段与另一条独立的东向段混在一起。故沿用 [E7 扩域的空闲位与位置排斥检查](../../tieoffs/e7/audit.py)，对普通目的中的真同码另做独立复核，不能只检查所选值刚好相符。

1. 按 54+108 份筛查候选附加位。检查 2,450 处锚点，排除已有表、常量、时钟、选择字段及彼此间的重叠。只保留固定选源下不变化、不同选源有区别、未用时电平一致的字段。
2. 补位后须重新验证 71 份未参与扩域的布局及定向对照原件。在新位上如来源漂移、存在跨位置干扰或仍然同码，保留失败。证据只支撑复核过的相对字段和接法。交接时另列已覆盖但仍在旧域上的目标，避免混用。

```bash
"${probe[@]}" --out "$p/serial-source-fit" widen "${history[@]}" "${e5[@]}"
"${probe[@]}" --out "$p/serial-source-a0" widen "${history[@]}" "${e5[@]}" \
    --candidate "$p/serial-source-fit"
"${probe[@]}" --out "$p/serial-source-final" review "${history[@]}" "${e5[@]}" \
    --plans "$p/serial-source-plans" --vendor "$p/serial-source-vendor" --widened "$p/serial-source-a0"
```

已选目的原字段必须仍是扩展字段的真子集，所有旧位保持原值。`data/links.json` 仅列新增来源；`data/upgrade.json` 的 `upgrades` 另列同类端点的原写入及补充位，不能将其计作新接法。两个文件都只用于目标窗口的受控对照。

初版 `d9552ad63` 在 162 稿中选出 3 个附加位，71 稿的未启用位置检出电平变化，整组拒绝。仅靠某一稿单独变化，无法证明该位受 A0 控制。重新筛选沿用[原有跨位置门槛](../../separate.py)：每个电平分别至少在三个实际位置和两份文件上出现。对候选仍完整核对原 71 稿，另用非目标单网资料复查，不把旧稿重放计作新的独立题。

新制 3 组双向对照，每组同一网改为北向长段或东向中点，接收位置、实际驱动、电极及其他网不变。每组随附原定位复原稿；不可使用待验分支或上述两种来源在先前布局出现过的位置。旧位须相同，新字段须为两个不同的已测码；如果两者无法区分或读到其它来源，保持 A0 缺口。

```bash
"${probe[@]}" --out "$p/serial-source-pairs" pairs "${history[@]}"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
    --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$p/serial-source-pairs/data" \
    --out "$p/serial-source-alt"
"${probe[@]}" --out "$p/serial-source-compare" check-pairs "${history[@]}" "${e5[@]}" \
    --plans "$p/serial-source-pairs" --vendor "$p/serial-source-alt" --widened "$p/serial-source-a0"
```

[首次结果、原同码反例与补位后的独立对照](../../../../../docs/stage-194-eg4-serial-sources.md)。

## 核对与模式控制位的交集

`review` 交出原始观测值，联合图再按[独立模式对照](../../../tdcarry/modes/README.md)裁去 E5 中的 6 个模式位。A0 12 位不得与已测模式位置交叠。下面另验两类选择的全部锚点，检查本次所有 53 处和升级的 5 处，移除模式位后每个值仍必须唯一。

```bash
"${probe[@]}" --out "$p/serial-source-ownership" ownership --final "$p/serial-source-final" \
    "${e5[@]}" --widened "$p/serial-source-a0"
```

## 第七份联合包仍有置位缺口时如何定位

起点 `7c239165b`。第七份串口联合交付的剩余高位中，本轮负责一处有非目标单边试验的同源接法（记为 `previous_arc`）和八处同址历史中多条网表现相同的缺口（`confounded`）。沿用[电平混淆反例](../../../../../docs/stage-194-eg4-serial-sources.md)与[单边断开对照](../../../tdcarry/modes/outside/arc_fields.py)。这是既有工程的缺项定位，不计独立题。

- 用目标布局清单确认物理出口、接收端、同一有向边及已知写入。目标差异分类可用来缩小待查的接线集合，不能据此生成位置或电平。候选地址与新增值只取自**其它布局**。禁止把同网多条边的联合变化认作某条边的配置，禁止填补没有实测的候选或固定字段。
- 对同一起点和终点类型，在非目标布局做单边断开，要求只改变一条有向连接，原位和撤回复原均与原稿完整主帧相符。对照是故意断路，不是可上板输入。每条接法须有至少三处不同非目标位置及两份实际布局的独立证据，原选码保留全部竞争来源；新位不得与既有资源、其它选择和模式地址冲突。保留在不同目标位置碰巧同值、对照后受其它设置影响的失败。
- 将新增位置和已知位置按目的分列，留存补前、补后、位置冲突、原码漂移和恢复结果。只有完成非目标校准的表才在独立步骤核对缺口与交接联合图；目标原生镜像和厂商镜像的比较仍由联合入口完成，不能以非目标校准代替。

### 同址共变只用于选择试验

按 `46cceb139` 的初步分类，以实际物理邻接和非目标历史筛查，从九处候选中分出 MI3 与边缘 I/O 两项供各自入口复核。本处锁定七个目标选择：同格 FX7、Q6 或来自上一格的 S2 中点驱动 D0；同格 Q5 驱动 A5；东向末端 E2 通道 6 驱动 A1；西邻 E2 中点通道 2 驱动 N2 通道 2；同格北向长线 N6 末端通道 2 驱动 E6 通道 2。

只从 233 稿及先前独立 42 次改道的实际请求取样，优先同一份布局上的不同单边改动。每类取三处，各次均另留与原件相同的控制稿。单边断开须从相应非目标原件解析出新增高位且三处相对位置严格相同。按原已知选择加上新确认的相对位置，枚举所有出现过的选源与闲置电平；保留之前的同码见证。与原选择码冲突、同码异源、复原不符、未用时漂移和已占用位均拒绝。与本轮其它组按物理目的去重，不能在两个入口各自填同一处。

同机复跑，沿用上面的 233 稿检查 `serial-source-archive-1`、单网 `serial-source-plans-2` 原件及其 TD 输出 `serial-source-vendor-1`。另需第七份联合包、坐标表、原模式和单边差分原件，见[挂载清单](residual.py)。用于控制的单改仅断开指定线，其余物理接线不变。控制程序刻意不挂载待测图或传输。

```bash
study=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.sources.residual --archive "$ARCHIVE")
"${study[@]}" opens --out "$p/serial-source-opens"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
    --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$p/serial-source-opens/data" \
    --out "$p/serial-source-cuts"
"${study[@]}" calibrate --probes "$p/serial-source-opens" --vendor "$p/serial-source-cuts" \
    --out "$p/serial-source-calibration"
"${study[@]}" augment --calibration "$p/serial-source-calibration" --out "$p/serial-source-augment"
```

最后一步只核实目标物理选择与旧图，相同码要还原到同一物理来源。输出 `data/increment.json` 逐项列已有与新加位址，`data/upgrade.json` 按原位置和值扩展测得的字段。只将后者以 `--extra` 交给联合入口；这些增量不能替代原来的选择。
