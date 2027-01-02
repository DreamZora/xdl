# 表值相同，出口可以不是加法结果

2027-01-02 UTC · 预登记 `310d2fcd` · EG4S20NG88 / NA · TD 2026.2_SP1 · [原 2,927 位对照](../joint.md) · [独立取数选择](../selector.md)

[原分频灯](../feedback.py)检查六片 L 的 24 张表和五条进位专线，但其 `SUM` 和 `FUNC5` 输出选择从 PNL 取得。此次保持真值与接线，检验输出和模式能否从主帧单独识别。许可内的本机离线对照；原始 PNL、传输与实测位表均不入库，禁止下载到芯片。

## 为什么不能直接按属性数分配位

[UG301 v1.5 §19.3 第 39～40 页](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/使用指南/8fh487dsjhwre78gion3q4/UG301_EAGLE%20Series%20FPGA%20Libraries%20Guide%20for%20HDL%20Designs.pdf#page=45)区分两组 D/E、C/MI、F/FX 和四个和输出。[Yosys 的接口](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/techlibs/anlogic/eagle_bb.v#L810-L856)只给参数和默认值；[位置图和主帧长度](../../../../docs/stage-194-eg4-public.md)不说明编码。[VPR 的未使用字段、共享资源冲突和未计入的硬连线](../../../../docs/studies/pir-regressions.md)分别对应属性未实际编码、不同属性共用物理位、专用线不出现在普通走线表三种风险。[此前 FUNC7 能重载但缺弧](../../../../docs/stage-194-eg4-halves.md#func7-与-lutg-相差一位不能凭这一位证明七输入贯通)已表明不能由属性名或工具成功退出推断硬件行为。

- **校准选择。** 只用[双寄存试验](../selector.md)第二轮已稳定重载的 x1y56 两片 L，输入寄存器仍取 MI，四张真值表为零。基准 `MODE=LOGIC`，两组 `CMIMUX=C`、`DEMUX=D`、`LSFMUX=LUTF`、`LSFXMUX=LUTG`。每次只改为 `RIPPLE`、`MI`、`E`、`FUNC5`、`SUM`、`FUNC6`（FX0）或 `FUNC7`（FX1）之一。先确认目标属性保留、其余属性、位置、真值及有序接线不变；验每份整个文件和帧校验。所有差异只计主帧负载。单改不变的字段保留为不可辨认，冲突位置不计作独立位。
- **联合与跨址。** 分别验证两路选择 5 输入、两组 F/FX 同时求和、两路 D/E 和 C/MI 联动、全部进位相关选择及恢复。仅按先前固定的 [M 表平移](../../tddata/sites.md)预测 x38y4 两片 L 的选择值与完整变化集合。禁止把联合或异址结果用于初次训练。若无关设置也变动，保留首差，只给出原环境结果，先明确原因再另行试验。对同时启用两组物理位的 `FUNC5`、`SUM` 等按选项比对**整组**码；不能逐一解释为独立开关。
- **真实进位上下文。** 在手写灯中间相邻两片保持四张表与所有布线，只切一个和输出到对应的 LUTF 或 LUTG；另切两组选项、只切 MODE、只换 DEMUX、撤回。校准预期须对真实设置和实际主帧差分同样成立，未重现的选项不写入原生包。另对五个 FCO→FCI 连接各自移除一条完整专线记录，再移除全部；除指定移除和物理临时编号外不得改变任何接脚与接法。若配置无差仅说明该传输未给出单独的链路选择，不能宣称硬件不需要进位或寄存器间自动连通。
- **Xumi 交付。** 仅使用 [Actions 53278589939](https://github.com/DreamZora/xumi/actions/runs/53278589939) 的 `d1bfd340`。把可外推且可区分的选择用 schema 2 站点写位附着于对应段或逻辑出口；不为未声明项补默认，不将手写灯参考或 TD 位流用于原生外围，不覆盖既有地址。保持分频灯编制包的 2,927 个位置和七稿的实际拓扑，逐份比对每个绝对值、相对首稿的 1,259 帧负载变化（0、2、49、51、51、2、0）和恢复。分别从实际字节核对新增选择与原来 51 张表，检查原生单元与两份灯副本。缺声明、置反、错片或同址相反写入、签名不变却换错出口都须检出。读回反例须重算校验。对相同声明的[其他真实布局](history/README.md)另行统计。这些实验不能替代全片布线与未公开的延迟、上电或硅验证。

## 在许可内的 TD 同机环境复跑

ARCHIVE 为已有的私有归档根，原件子目录见[挂载表](__main__.py)，包含两处双寄存器第二轮、手写灯稳定重载和已验证的 M 表训练。TD 和 LICENSE_DIR 指向本机授权程序、许可目录。仅用普通命令行在断网环境中运行，脚本不挂载设备。NEW 为新的私有空目录。先在隔离环境从用户 PNL 生成每次仅改目标属性的控制，四组分别运行，保留失败并继续独立输入：

```bash
export ARCHIVE TD LICENSE_DIR
run=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.modes --archive "$ARCHIVE")
"${run[@]}" --out "$NEW/plan" prepare
mkdir "$NEW/reloads"
for label in train remote chain breaks; do
    bash experiments/stage197/tdcarry/modes/capture.sh "$NEW/plan" "$NEW/reloads" "$label"
done
pairs=(--inputs "$NEW/plan" --captured "$NEW/reloads")
"${run[@]}" --out "$NEW/train" train "${pairs[@]}"
"${run[@]}" --out "$NEW/verify" verify "${pairs[@]}" --calibrated "$NEW/train"
```

训练和复查只共享 `train/data/controls.json`，不共享异址的实际取值。每个字段按其相对此逻辑块第一张表地址的有符号偏移记录；同一选项的所有位置组成一个整体。读 `train/report.json` 的单改和联合差集；再核 `verify/report.json` 的异址、整机改动和专线差集。不从无差异推导选择码。

## 共享位反例与复查顺序

在首组 x1y56z2 的单改中，`MODE` 的 4 个变化位置与两个 `DEMUX` 单改各重合 1 个；`LSFMUX` 由 LUTF 到 SUM 无变化。初始“每项独占地址”的读法失效。保留首次训练失败。以下解释只基于首组单改，先固定再看异址与手写灯：

1. 只在两片各自的单改中扣除与两个 `DEMUX` 重合的位置，剩下的完整码为 `MODE` 候选。要求每片的重合位置恰为那两个输入选择，且都与 E 的取值一致。未经验证的交叉组合 `RIPPLE + D` 不能按独立输入选择填写。用手写灯两片各自单改 `E → D` 检查“进位强制 E”与“仍可写 D”哪个符合；若都不符，不把这两组选项写入。两个不同设置不能由一份编码唯一反推时，不借 PNL 标签声称能区分。
2. 对两个 F 选择，LUTF 与 SUM 若同码，只接受 `FUNC5` 或“非 FUNC5”这个区别。对两个 FX 仍核对全部选项。保留每个请求对应的完整物理编码给[历史复查](history/README.md)，单列同码数。每个物理位只分配给一个所有者。手写灯换一个 F 时若仍同码，只能证明此次传输不区分这两个选项。
3. 用剩余单改独占的位置和以上组合规则预测同址联合、异址与真实灯。每份报告保留完整变化集与预测的差额，未确认的组合不可进入原生增量；不从被测灯学习任何位置或码字。首个失败后保留其余样本，包括断开专线的反例。

`model` 只挂载训练数据、核验摘要及原包。它将选择字段记为已匹配站点的写入，不新增路径、不接触待比较的灯。用校准后独立的 `verify` 及 [history](history/README.md) 核对正确性，再做下列离线生产与读回（`CARRY` 为原 TD 实验归档中的 `tdcarry` 目录）：

```bash
"${run[@]}" --out "$NEW/model" model --calibrated "$NEW/train" \
    --verified "$NEW/verify" --part "$CARRY/join-1/model/expanded"
"${run[@]}" --out "$NEW/production" produce --model "$NEW/model"
"${run[@]}" --out "$NEW/read" audit --calibrated "$NEW/train" \
    --production "$NEW/production" --previous "$CARRY/join-prod-1" \
    --vendor "$CARRY/join-td-1" --requests "$CARRY/join-plans-2/inputs"
```

私有的 `model/data/extra.json` 按原站点分开列出新增的地址与值。合图时先检查与旧包、其他新增字段的交集及冲突。它不是额外的可执行依赖。`produce` 使用无 Python 的单程序环境，只有 `device.toml`、编制包、普通 Xumi 工程和引脚输入可见。重放分开核对 `circuit.json`、`layout.json`、站点写入、比较键、全部帧校验、旧窗口和新增字段绝对值、两种灯态与所有计数。控制别名保留候选集合，不按请求值消除歧义。

### 同一地址也被上一次 E7 训练选中

第一个 75 位增量交给合图后，与之前 36 个常零接地脚的结果比对发现：三处 E7 各 9 个候选位置，有 6 个与 z3 选择位重合。校准中的接线完全相同；这六位仍能随模式、D/E、FX 的单独选择改变。因此先保留六位在选择组的归属，不按值相等视作两个独立功能，也不靠忽略冲突得到成功。旧 9 位结果原样保留。

冻结以下复核条件，再检查原两批接法：

- 比较每份 L 选择候选与两组 E7 入口；各处交集必须是模式 2 位、两路 D/E 各 1 位、两个 FX 各 1 位，且与本灯的接地请求一致。用两个不同的单项设置证明 6 位不能归为 E7 独占。核对未选择这些功能时的 E7 三个剩余位置，再核对单改后的相同值。
- 不增加其他位置，保留原有 3 个未重合字段。查原先的 108、72 份，按其物理接线和实际传输统计全部 E7 源、未用端点和相同码；非接地若与接地候选相符，即不能仅凭这三位判定接地。即使无误，仍只限所见来源。使用同一批资料来排查先前的混淆，不记作新盲样。
- 独立从三处接地和六段选择的实际写入求交。声明不符、同址异值、原请求被覆盖均拒绝。只公布统计，输出剔除同址后的私有候选供后续第 194 阶段联合检查。

### 不改模式，单独断开 E7

[剩余三位的首次检查](evidence/ebf80366/rejected.json)在非地输入中误认了 3 + 3 次。不得据此交付仅有三位的独立接地判断。保留九位的联合核对，另以手写灯的三片 z3 各自只断开 E7、同时断开三处、恢复，再以原生导出的灯同样复核。两份灯均只改一个地网内 E7 接收脚声明及对应两段，其他接线、选择与表必须相同。只从手写灯的断开和有地两种传输推导同一平移下改变的位置，不把重合的模式位当作可选接地。若测得不同于前三位的位置，按两批原始接法检查是否真能区分所有已见地和非地；不能用出现次数过低作为剔除误认的理由。

- 先从手写灯确定独立变化，再检查另一列每个有地、失地、联合断开与恢复的完整帧差异及所有已选模式码。断开与已连传输相同、位置受其他写入占用、或新增字段犯旧误认，均保留原来的接地歧义。
- 新候选在 180 份已见归档上做回顾性排错。另在此前未做此次 E7 断开校准的 52 份布局核对全部 E7 端点及闲置块，分别记录三位、九位、受控差分各自的误认。单次改动只提供这一路的变化集，不据此宣布整组位就是完整开关。

手写灯第一处失地使两位清零，而原三位只写一个一。为区分必要位和充分条件，另登记“未重合的三位与受控变化并集”，逐一保留受控差分、原三位、原九位和并集各自的误认数。若并集中出现未测位置，与原配置、模式和地线核对是否冲突；只有在独立复核没有误认时才能用于消歧。

### 复跑 E7 重合和缺失位

`CARRY` 的训练、核对和接地包来自原 36 个输入的实验，`modes-plans-1` 是本次 78 份控制请求的原目录。复跑时须让其下 `data/chain/base` 指向同一批的手写灯请求目录。第一次只读归档，预计返回非零并留下上述误判；若是其他错误先检查私有日志。第二次新建目录，普通离线 TD 只加载两列各六个请求。两次均不动第一次校准所得候选。

```bash
grounds=(--calibrated "$NEW/train" --confirmed "$CARRY/tieoffs-e7-verify-1"
         --ties "$CARRY/tieoffs-model-2")
"${run[@]}" --out "$NEW/three" e7 "${grounds[@]}" --captured "$NEW/reloads" \
    --training "$CARRY/tieoffs-e7-train-2" --model "$NEW/model"
# 保留 three/report.json。预期触发 E7 ambiguity。
"${run[@]}" --out "$NEW/taps-plan" taps
mkdir "$NEW/taps-runs"
bash experiments/stage197/tdcarry/modes/capture.sh "$NEW/taps-plan" "$NEW/taps-runs" taps
"${run[@]}" --out "$NEW/taps-check" residual "${grounds[@]}" \
    --inputs "$NEW/taps-plan" --captured "$NEW/taps-runs"
```

`taps-check/data/combined.json` 给出可比对的四个相对位置，`extra.json` 只列分频灯原接地包缺少的三个绝对位置，按所属进位段分开。入合图前保留接地和模式两组的地址核对义务；同址同值的选项只写一次。结果见[主报告](../../../../docs/stage-194-eg4-modes.md)。
