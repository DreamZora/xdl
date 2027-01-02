# 串口控制支路：先定接线，再核对传输

起点 `44ec21515`。固定[串口原件](../README.md)的 timing-23，独立统计 20 个使能、46 个复位和 1 个常量接收脚。对照全图按真实导体交接垫侧与普通数据段，不把接到共享段算作已接到控制脚，也不把逻辑区的选择位当作已实现触发器。

- 先在主机断网环境按原 54 份位置、108 份训练和排除目标后的 71 份复核建立码表。沿用 323 种来源；只复用[分频灯](../../reset/README.md)的分析方法，禁止套用见过目标的位表。新位置、接法和恒连须有其他实际接线与独立核验。样本不足时另作普通 TD 接线对照，记录来源和未决项。不得从本次目标传输反推，也不能将该工程标作盲测。
- [RapidWright #1404、#1412](../../../../../docs/studies/pir-regressions.md)涉及分支、直通与固定弧恢复；按完整导体核对有向前驱、共用段归属与逐脚路径。缺码、同码异源或只见过默认值不得当作恒连。提供目标外采集的完整已观测候选，不用挑选单一合法取值规避歧义。
- 分开保存接线预测与读回。按原生图中的每个选择检查真实配置位与来源，故意错接、改坏选择并复原，对照初次结果。联合原生验证只认实际交付，不改变旧图覆盖分母。保留未证实接线，不公布原始传输、位表或报告，不上板。

## 复跑控制图

从 `65b652449` 的[串口底账](../README.md)取 `serial-inventory-2`，用 `b72063037` 的串口普通选择入口 `experiments.stage197.tdroutes.serial.sources` 的 `history` 子命令获得排除 timing-23 的 233 份校验后主帧。源档、程序、对照环境和挂载范围沿用[串口核对](../README.md)，来源扩展固定 `serial-review-1`。以下仅限已授权的断网主机，所有空目录由命令新建，$TD 与 $LICENSE_DIR 由维护者挂载。

```bash
p="$ARCHIVE/tdcarry"
run=(taskset -c 4 python3 -B -m experiments.stage197.tdroutes.serial.controls
     --archive "$ARCHIVE" --inventory "$p/serial-inventory-2")
"${run[@]}" --out "$p/serial-control-trials" --prepare
flock -x "$ARCHIVE/.td-session.lock" taskset -c 4 python3 -B -m experiments.stage197.tdroutes.reencode \
    --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" \
    --inputs "$p/serial-control-trials/data" --out "$p/serial-control-vendor"
"${run[@]}" --out "$p/serial-control-model" --history "$p/serial-source-archive-1" \
    --requests "$p/serial-control-trials" --vendor "$p/serial-control-vendor"
```

- `trials.py` 仅改非目标布局上的一个网。三次异名对照把入口末端改写成同一线段的中点，原始帧应全部不变；两次把折返点移到其他行，要求中间段改变、原接收端不变。四个原布局各恢复一遍，核对全部重新导出的接线、约束装载、诊断及原主帧。
- `fit.py` 与 `project.py` 排除 1,042 个已知相对位置、逻辑表、常量与原控制字段，按前 162 份的活动与闲置站点找出新增位置，再检查 71 份。新选择的码必须在至少三处位置和两份记录中观察到。按当地导体和真实入边核对整组同码拼写，只合并确实能判定选择唯一的组。早期调查用过大的邻域读取，超出主帧被拒绝；正式流程只检查全部 2,450 个位置上都在界内的候选位。
- 产出 `data/links.json`，按[串口联合流程](../README.md)用 `--extra "$p/serial-control-model/data/links.json"` 替换该组输入；实际重编、交付以后再执行读回。以下用第 4 份联合交付说明读回，若新命名须改为本次真实目录。校验要求这一组 37 处全部实际入选。

```bash
taskset -c 4 python3 -B -m experiments.stage197.tdroutes.serial.controls.readback \
    --archive "$ARCHIVE" --inventory "$p/serial-inventory-2" --model "$p/serial-control-model" \
    --native "$p/serial-integrated-native-4" --out "$p/serial-control-replay"
```

`readback` 只拿已选描述、底账、目标传输、隔离原生交付和恢复件。按实际电极查回 67 个接收脚与两个相关垫，每个端点注入错接；各选一位改坏 17 处编码并重算所改帧校验，要求全部被控制选择检查拒绝。核对[结果与边界](../../../../../docs/stage-194-eg4-serial-controls.md)。

## 失去显式 MI 入口的首级状态

从 `69e7aa81a` 另作定向试验。目标为 timing-23 的 `x35y23z1q0`，用户物理接线报告选择 MI、未列出 `mi[0]` 的来源。保留该缺项，不向原来 460 个显式接收脚追加虚构入口。禁止从源码的 `next` 值推断上拉、从上电初值推断数据输入，或将未走线解释为零。

- 先查目标外实际布局，以正常 TD 用户接口同时检查接线导出、实现后 Verilog、MI 与其他数据入口的选择、有效取值来源和取数相关位。区分真常量、未连、默认脚、选择了另一条路径及被逻辑化简的不同情况。参考[恒连与复位风险](../../../../../docs/studies/pir-regressions.md)保留默认、显式选择与撤销的区别。
- 用非目标原件单改接入或控制，保留其他网络、端点与物理位置。只允许把独立证实的接法和可区分的字段移到目标，另由实际目标结果逐项复核；冲突、未复现或无法消歧继续报未知。反例至少交换来源或改变数据选择，对照撤回后完整主帧。独立核对行为只使用经确认的输入，不以设计预期补空。

### 保留复位线路，只改入口选择

另核对 `x35y24z1` 类别的 SR1。选三份其他布局复现 `n2end3`，一份双 F 取数的等效中点拼写作对照，只将复位属性在 SR、INV、关闭和恢复之间切换。要求线路、时钟、站点不动，检查整组主帧变化与原登记的控制字是否足以区分实际复位和关闭。若单独的取值不足，将完整上游接线作为另一个条件，不以网名猜测复位行为。

### 显式常一接入的替代图

保留首级原稿、缺脚与常一同帧结论。另在同一布局空余物理资源上显式使用一张实测常一表，接到同一 MI 引脚。仅用已有物理表选择、已知导体和过往的选择码，先预测新增接线字段，再独立读回一、零、撤回与原件。只有实际接线和表内容都能从镜像辨认且不改变其他网，才向独立读取器提供新变体。不得把有显式来源的变体追记为匿名原稿通过。

## 定向 MI 和 SR 复跑

先按 `7ab584a04` 的串口状态流程得到第一版 `serial-state-1/data/book.json`。这里必须保留旧版的 SR 同码反例，不能读已修正的状态表作为原依据。用 `b72063037` 的 `history` 得到 `serial-source-archive-1`。定址对照采用[原时钟物理试件](../../../tdclock/fixtures.py)，自建的单片 Verilog 只用于获准的离线 TD 对照。

```bash
p="$ARCHIVE/tdcarry"
mi=experiments.stage197.tdroutes.serial.controls.mi
control=(taskset -c 4 python3 -B -m "$mi" --archive "$ARCHIVE")
vendor=(flock -x "$ARCHIVE/.td-session.lock" taskset -c 4 python3 -B -m)
env_td=(--td-root "$TD" --license-dir "$LICENSE_DIR")
adc="$ARCHIVE/td/20270101-066b90fb/yadan_monitor/default-1/inputs/top.adc"
source_pnl="$ARCHIVE/tddata/special-28e455b1/yadan_monitor/timing-23/td/design.pnl"

"${vendor[@]}" "$mi.fixture" "${env_td[@]}" --out "$p/mi-sites"
"${vendor[@]}" "$mi.implementation" "${env_td[@]}" --archive "$ARCHIVE" --out "$p/mi-target"
"${vendor[@]}" "$mi.acquire" "${env_td[@]}" --inputs "$source_pnl" --adc "$adc" --out "$p/mi-replay"
for group in prepare reset local; do
    "${control[@]}" --out "$p/mi-$group" "$group"
    "${vendor[@]}" "$mi.acquire" "${env_td[@]}" --inputs "$p/mi-$group/data" \
        --adc "$adc" --out "$p/mi-reload-$group"
done
"${control[@]}" --out "$p/mi-verify" verify --sites "$p/mi-sites" \
    --reloaded "$p/mi-reload-prepare" --target "$p/mi-target" --replay "$p/mi-replay" \
    --sr "$p/mi-reload-reset" --cross "$p/mi-reload-local" \
    --state "$p/serial-state-1" --history "$p/serial-source-archive-1"
```

实际第一次跑定址时按 `--sites x1y56z1`、`--sites x3y54z1 x38y4z1` 分开，核验时 `--sites` 同时给两个目录。另一次 timing-6 的用户 PNL 重载只用于识别导出格式，最终读回以目标原始实现和重载配对，不能把第一次格式观察算作独立验收。三个串口 MI 布局分别为 timing-14、runtime-17 和 area-1；同线复位为 timing-6、timing-41、timing-20、area-12；局部线四层分别为 timing-13 和 timing-6。只提交 [9c62b9182 摘要](mi/evidence/9c62b9182/report.json)，私有 `mi.json` 记录原始语义的证据来源和匿名读回边界，`sr.json` 记录双位判断及已由路由占用的位置。

## 让常一变体可以从镜像读出

先取得串口 timing-23 第七版联合观察包 `serial-integrate-7`，不读取其传输。沿用上一节变量。预先生成两份改线及预测和一份原接线，随后才启动 TD；核对阶段另挂载 TD 复验结果与原目标传输。

```bash
"${control[@]}" --out "$p/serial-control-mi-explicit-1" explicit \
    --prepared "$p/serial-integrate-7" --history "$p/serial-source-archive-1"
"${vendor[@]}" "$mi.acquire" "${env_td[@]}" --adc "$adc" \
    --inputs "$p/serial-control-mi-explicit-1/data" --out "$p/serial-control-mi-explicit-td-1"
"${control[@]}" --out "$p/serial-control-mi-confirm" confirm \
    --prepared "$p/serial-control-mi-explicit-1" --vendor "$p/serial-control-mi-explicit-td-1"
```

`explicit` 检查空位、原图已用导体、两个有向选择的唯一性、异址观测及地址冲突。由[原表行定位](../../../../../docs/stage-194-eg4-halves.md)确定 F1 的 16 个位置。私有的 `one.json` 和 `zero.json` 给联合流程用于原生交付，两个选择和全部表行分别列出。`confirm` 复查原件和修改后的物理网表，从所有 1,259 帧反查选择、表值及完整差集，以缺少接线的原稿作为反例。核对[变体记录](mi/evidence/a7715a654/report.json)。该变体不依赖原文件重载时丢失的隐式输入。
