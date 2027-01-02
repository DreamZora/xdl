# 串口监视器的封装终端和边界选择

2027-01-02 UTC，起点 `44ec21515`，目标 `yadan_monitor/timing-23`。只用 TD 正常批处理，授权主机、CPU 3、独占锁、隔离文件和用户自有设计，禁用网络和实物设备。真实模型为 EG4S20NG88，NA，LVCMOS33。[整机路由](../../../../../docs/stage-194-eg4-serial-routes.md)中有 3 个非时钟的焊盘目的，另有两个向片内传输数据的输入。原图位置和 PNL 已经用过，不能记为盲测。输入根之后的远线、控制与时钟公共分配分别核查。

- 按[上游反例](../../../../../docs/studies/pir-regressions.md)、[已知的 33,436 对重复](../../../../../docs/stage-194-eg4-graph.md)与[焊盘七稿实测](../../../tdpads/modes.md)，先辨别实际站点、管脚和输出寄存模式。保留 P34 时钟和 P50 按键在原灯中的独立输入设置，复核 P52 的 D、CE、RST、寄存器设置和驱动选项，另查 P54 的输入设置。不按脚号平移位表。站点配置和选源分开，只在触发该终端时写入；不能用无关站点替接驱动。
- 另取已知 TD 布局 `timing-1`、`timing-6` 和 `default-15`，分别含同址同接法的 D、RST 和 CE。校准不读取目标传输。除去对应的一条 PIP 以测位置和极性，按独立来源和替换路径核验，不能把故意中断的线路计作可用电路。沿用[既有实验](../../../tdcarry/transport/README.md)的无网和无脚隔离，核实 P54。输入上拉和迟滞、输出寄存和驱动套用单项实验，更换选项必须同时保留其他属性、原始网和所有有效帧。输出共同码需另找无路由常量输出和不同位置的对照。未能辨认的声明留空，不用目标镜像求补码。
- 逐项核对五个目的：D 末端、使能和复位各一处局部线及最终端。两处中段各有同根同目的的两条边，按 PNL 实际中段与边界反折接法分别重载，比较实际位置和选择码；若别名不对应可用候选、或原码失去唯一性，记录失败。另对错误来源、错位与撤回做负例。完整路径只计入原生图实际布通且独立读回一致的部分，不能从少数位置的命中推断完整电气行为或时序签核。
- 生成输入为明确的器件描述与边界约束，以新增站点和选源文件交给整图使用；在独立核验进程读回全部新增位（包括零）、受测终端和 1,259 帧。错接、反向、重算校验后的错误位仍须检出。未做交换或无法独立校准的项单列。禁止用未验证项推断全器件配置或供上板。

## 校准采集

所有路径为绝对路径。依赖同机获准 TD、Python 3.11+、bubblewrap、Bash、flock。[上次焊盘采集](../../../tdpads/modes.md)的原件保留，`ARCHIVE` 和 `TD`、`LICENSE_DIR` 沿用其设置。私有结果均在 `tdpads` 目录中用独立名称保存。

```bash
export ARCHIVE TD LICENSE_DIR
out="$ARCHIVE/tdpads"
sample=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.pads --archive "$ARCHIVE")
collect=(bash experiments/stage197/tdpads/capture.sh)
"${sample[@]}" prepare --out "$out/path-in"
"${collect[@]}" "$out/path-in" "$out/path-out"
"${sample[@]}" electrical --out "$out/setting-in"
"${collect[@]}" "$out/setting-in" "$out/setting-out"
```

仅用 `timing-1` 等另四份实际布局以及默认串口接线；`timing-23` 的传输不提供给校准或生成。重复端点先比较两种别名，再用现场相同目标的不同接法验证。若重载发出错误或警告，不用于原生交付。

## 对照和冻结

首次读取准备时，脚本与已挂载的 `controls.py` 重名，未能导入图核查器；改为 `port_edits.py`。19 份单线控制均可保留指定的 PNL（只容许重新分配物理序号）。每次单独移除一项都清掉两个位置。两处中继分别保持原逻辑驱动并把 `e2mid` 改为 `w2end` 后，一位清零、另一位置一，与直接移除的两个清零不同。反折与正常接入必须按完整码区分；不能用同一驱动身份将两者去重。另有真实布局为这两个目的各提供至少一种别的来源。保留每个目的的全部观测地址、已确认来源和未接入的零状态，编码不唯一时拒绝。

22 份单项焊盘校准确认 P52 的 DRIVE=2 与 12 在本次控制条件下恰好都清除原 DRIVE=8 的三处位置，不能据此区分 2 与 12。只给默认 8 的实际布线交付位置。后续保持全部状态控制与实际引脚和极性，在另一个布局复核寄存、组合、电气与混合变化。组合的全主帧差集须为预先登记单改的并集，各次撤回恢复原值。输入脚占用与选源分开，在两份不同布局移去 RX 网后再移去输入端，要求额外差集相同。另用 LVCMOS33 的 P52 与 P51 各放低电平、常高、直通和三态输出，要求 DRC 没有警告；常高输出没有路由时，单脚特有位须由低电平、直通和三态对照复现。不把输入位置和输出选源拼为同一字段。

```bash
"${sample[@]}" switches --samples "$out/path-out" --out "$out/path-read"
"${sample[@]}" settings --samples "$out/setting-out" --out "$out/setting-read"
for action in review remove; do
    "${sample[@]}" "$action" --out "$out/$action-in"
    "${collect[@]}" "$out/$action-in" "$out/$action-out"
done
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.serial.pads.solid \
    --td-root "$TD" --license-dir "$LICENSE_DIR" --out "$out/solid"
```

## 受测两根折返线

```bash
"${sample[@]}" codes --samples "$out/path-read" --out "$out/codebook"
```

需已有串口端点清点的 `tdcarry/serial-inventory-1/data/ledger.json` 与布线图 `tdgraph/b919edc3/td/x0y0_x40y71_dr_object.dmp`。用 `timing-6` 的 RST、`default-15` 的 CE 分别测量。移除实际的 `e2mid` 路段，原来两处为一的位置都应归零；改为同一长线的边界折返 `w2end`，预期保留原二位中的一位，另一位置换为不同位置。另有一份 `area-19` 确认从不同的起点进入同一 RST 局部线，`timing-6` 的同一 CE 局部线则从另一处更远的入口接入。仅对本次明确测过的编码区分路径，不能由 2 条相同物理端点记录推断它们在图表中的序号。每处编码都需同时核对已观察的零和一。

## 输出合并与独立重放

```bash
"${sample[@]}" calibrate --samples "$out/setting-read" --review "$out/review-out" \
    --absent "$out/remove-out" --solid "$out/solid" --codes "$out/codebook" --out "$out/sites"
```

沿用先前 `tdpads/training/model/fields.json` 与 `tdcarry/transport-inv-train-2/data/fields.json` 的 P34、P50 普通输入单改和占用证据。P52 的常亮特有位须在常低、直通、三态重复后才能扩充输出模式；单独核对 P54 输入。组合更改必须命中每个预测差分的完整主帧集合。报告只记录数量，私有交接为 `sites/data/selected.json`，其中 `links` 是受测选择，`pads` 按电极名唯一列出额外写入，不按复位和使能端重复计数。

## 原生终端图

```bash
"${sample[@]}" package --codes "$out/sites" --out "$out/pkg"
"${sample[@]}" produce --samples "$out/pkg" --out "$out/delivery"
"${sample[@]}" verify --codes "$out/sites" --paths "$out/path-out" --samples "$out/delivery" --out "$out/audit"
```

使用 [Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404) 的 `eg4-53313691404`。只挂原生程序、系统库、编译后的站点与开关、[六个独立边界信号](boundary.xum)和各次引脚限制。三条输出支路从已确认的最后一段片内导体开始，三个输入直接观察其根。时钟按电极读取，未在这张小图中放置扇出树、寄存器群和板级接线。不能把接线边界读作串口行为。

受测五处开关取 `timing-1`、`timing-6` 和 `default-15` 已测编码，和四个垫模式合计 58 位；预测每条折返只改变两处，同时折返应各自生效，共四处。两根使能边都切断必须拒绝，恢复默认稿要求原生交付逐字节一致。切换和核验相互隔离，核验时才读目标传输。每份成功交付核对帧、全部 58 位、实际放置和网表；负例改一根驱动、实际数据开关极性、一条局部选择或焊盘码，错位后须重算帧校验再核对。

## 另一处与串口共同变化的位置

2027-01-02，`f9992bd7c` 后另查整图对照提出的 1 处假设：在 233 个布局里发生 93 次，与 P52、P54 和右半时钟分配都相关。仅相关不能推出归属。上游反例：相同导体的两段在单删其中之一时，另一个仍可在配置中占用共同位；也可能是多条串口支路共同具有的其他设置。不能把该位作为串口或板级常量。

- 重用两个非目标实体布局的输入移除、属性变化和激活输出，区分输入、组合输出和寄存输出。另在 `default-1` 与 `timing-6` 中，独立移除时钟进入输出垫的最后一段，对照同时撤回输入支路与多边成组撤回。若单删没有变化，按共享路段和实际驱动继续二分，保留原失败。只允许等价的 PNL 读回和校验正确的主帧；故意断开的稿件不作为合法用户设计。
- 以单项与组合的完整变化集交叉预测，要求两份非目标布局可复现，与既有站点、数据和时钟开关不重叠，恢复原设计全部 1,259 帧无差异。发现额外位置后再与假设核对；不能反取目标传输补全。归属不足或已被调用方覆盖时，不追加写入。

```bash
"${sample[@]}" release --out "$out/release-in"
"${collect[@]}" "$out/release-in" "$out/release"
"${sample[@]}" common --samples "$out/release" --codes "$out/sites" --out "$out/common"
```

复用[时钟对照](../clocks/README.md)的 `serial-clocks-plans-1`、`serial-clocks-cuts-1` 和 `serial-clocks-analyze-2` 非目标原件。先确认时钟支线上两处单改对应的已知位置以及两处无变化；用 `default-1` 同时删除进入和离开该分支的两个接线，扣除已有响应，检查新位是否能预测另一种布局、接收脚撤回及同组合增删边。只在共同段被使用时计一次，共用数据位不拆作新开关。
