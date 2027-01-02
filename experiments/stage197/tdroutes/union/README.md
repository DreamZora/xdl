# 把不同证据指向的导体放进同一张分频灯网络

2027-01-02 UTC · 基线 `310d2fcd` · [原来 73 / 88 个普通数据接收端](../../../../docs/stage-194-eg4-divider-routing.md) · [七稿分频比较、焊盘和取数](../../tdcarry/joint.md) · [原来 1,947 个已选路由位](../divider/evidence/d16fa251/report.json)。

## 先找出多重缺口，再验证组合

同一端点可以既经过同码位置，又在更远的导线上遇到未识别的来源。只按第一条缺失记录分别相加无法证明接通。固定原 88 个接收端、同一份 PNL 和物理邻接；仍区分其中原来的 73 条路径、同码 4 处、边界 5 处、缺来源 6 处。本轮不扩大到另计的 14 个片内复位、常量、输出垫或低位辅助表的内部接脚。

1. 先不读目标镜像，沿实际网络反向枚举到实际驱动，保留首次及后续所有缺口。普通选择须有唯一可复核的有向前驱、合法位置和已知位址；相同名字不能替代接线。借表按输入和实际输出逐一核对，分叉共用同一路径时按选择目的去重。物理前驱不能唯一还原时记录未决，不能臆造下一跳。
2. 将确认过的下边界、同码等价类与新来源共同加入，重查全部原路线和备选；某个新码若使旧来源不唯一，就留出失败，不以旧判据优先。接法可以分批验证，报告各次新增、退回和仍然未覆盖的原因，不能把其中一段的成功算作整根网。覆盖分母保持为 88。
3. 在原来 2,927 个有效地址、185 个去重选择和 126 个替代选择基础上复核实际交付。每个端点要有实际网络到它的实体脚，所有分支在同一时刻可用；不同目的不得写同一字段，其他站点、普通布线、直通表和时钟不能互相覆盖。同网同一目的不能选择不同的实际来源。原生工具只读编制包、源码与脚位。
4. 使用 [Actions 程序 `d1bfd340`](https://github.com/DreamZora/xumi/actions/runs/53278589939)，七稿的顺序、输入和变化量仍是 `0、2、49、51、51、2、0`。核查每个新增字段的所有 0/1，另验 1,259 帧相对原稿的完整变化集合、撤回字节。独立从实际传输逆查全部接线，再反查原生单元图和实际开关，按两个灯状态和 23 位计数穷举回放。原生交付和核验进程分开，禁止按已知目标传输补写未知设置。

[上游风险](../../../../docs/studies/pir-regressions.md)：沿用 VPR 开关序号变化、FPGA Interchange #76 直通占位、RapidWright #1412 共用路径恢复的反例。重排同一点的入边不得改变唯一前驱，补同码的第二个物理来源必须拒绝；断开一个新增接脚、让选择写位与原有控制相撞、占用一路借表均不能交付。故意以合法 CRC 写错位、交换原生端点或遗漏一条分支须独立检出，恢复后再核对。

仅在授权主机内断网隔离复查已有 TD 结果，生产不挂载 TD 或私有模型生成脚本。校准输入、导体、地址、原始报告与文件保留在受控目录；只提交自编程序、汇总、复跑命令。没有重做布线后电气规则检查和速度角签核，不可下载。

## 在已有离线记录中清点

ARCHIVE 指向许可内同机归档。按[原接线清点](../divider/README.md)准备已有输入，按[联合验收](../../tdcarry/joint.md)生成 2,927 位基准的两组用户物理记录、编制包与原生交付。归档内明确使用的子目录为 `tdcarry/routing-verify-1`、`tdcarry/join-1/model/expanded`、`tdcarry/join-prod-1/expanded`、`tdcarry/join-plans-2/inputs` 和 `tdcarry/join-td-1`。输出目录事先不存在；需要 Linux、Python 3.11+、bubblewrap。清点只读物理导体表、已有训练与接线，不挂待测的灯镜像或产生新的厂家工程。

```bash
p="$ARCHIVE/tdcarry"
audit=(taskset -c 3 python3 -B -m experiments.stage197.tdroutes.union --archive "$ARCHIVE")
"${audit[@]}" --out "$p/union-survey" survey
```

`report.json` 的 `initial` 每个端点只记第一处；`occurrences` 统计从各端点沿同网反向走到根时的每次缺口；`different` 另按导体目的去重。`sequences` 按端点归纳从接收者到驱动者的缺口顺序。逐线细目只在同机私有的 `data/gaps.json` 中保存。

## 同一图、同一组原生交付

`--edge` 取自[五条下边界路径](../edge/README.md)的 `private/extra.json`，`--aliases` 是[同码核对](../alias/README.md)得出的 `witness.json`，`--targeted` 是[异地接法对照](../divider/README.md#定向补齐六个缺来源的接收端)的 `data/targeted.json`。每个来源都有各自的交叉验证；本步骤只按原先的全部接脚和同网有向邻接重新求交，不把厂家交付的目标位作为原生输入。按 86 个端点的首批交付重放如下：

```bash
records=(--edge "$p/edge-prepare-1/private/extra.json"
         --aliases "$p/alias-prepare-1/witness.json"
         --targeted "$p/source-read-1/data/targeted.json")
"${audit[@]}" --out "$p/union-prepare" prepare "${records[@]}"
"${audit[@]}" --out "$p/union-native" produce --prepared "$p/union-prepare"
"${audit[@]}" --out "$p/union-check" verify "${records[@]}" --production "$p/union-native"
```

先对比 `prepare` 输出的 `report.json` 与 `verify` 的同名字段，再看 `produce` 的 `status.json` 与 `verify` 的七行 `cases`。生产只需既有 `eg4-53278589939` 的程序及动态链接库、`divider.xum`、显式器件和脚位文件，不读取校准和对照结果。读回进程重建所有候选的实际物理来源和码本，从每个接收脚反查原生和 TD 两组镜像，另从布局核对逐网逐脚绑定。每份都保留原 2,927 位；新增位只能属于完整通路。未能确认的路径必须在 `after.unresolved` 中另记；`data/pending.json` 保留每个悬而未决的接脚与原因。

采集期同一主机还有 TD 工作，故功能检查可用核 6，原生生产固定核 3；没有采集性能。为保留清点未完成的原因与分母，若缺少定向训练可不传 `--targeted`，但不能将此时的端点数当作完整交付。

在新的目录复跑第二批 87 个端点时，更换为下列记录，并按前述顺序分别使用 `union-prepare-2`、`union-native-2`、`union-check-2`。短转向只覆盖两个边界选择，其中一个还缺整条路上另一个独立的长线选择，故不能把两个接脚一同计入。

```bash
records=(--edge "$p/edge-prepare-1/private/extra.json"
         --aliases "$p/alias-resolved-1/witness.json"
         --targeted "$p/source-read-1/data/targeted.json"
         --turns "$p/edge-long-1/private/short.json")
```

### 覆盖 88 个普通数据接收脚

长线来源补齐以后，重查所有接脚、所有已选字段和全部原有备选。沿用上述 `audit` 与 `p`：

```bash
records=(--edge "$p/edge-prepare-1/private/extra.json"
         --aliases "$p/alias-resolved-1/witness.json"
         --targeted "$p/source-read-1/data/targeted.json"
         --turns "$p/edge-review-2/private/turns.json")
"${audit[@]}" --out "$p/union-prepare-3" prepare "${records[@]}"
"${audit[@]}" --out "$p/union-native-3" produce --prepared "$p/union-prepare-3"
"${audit[@]}" --out "$p/union-check-3" verify "${records[@]}" --production "$p/union-native-3"
```

用[第三批独立记录](evidence/e05ba350/88/report.json)核对 `after` 的 88 个接收脚、239 个已选目的与 126 个备选、13 处借表、4 处同码和 8 处下边界。七稿每份都要有 54 张网、2,428 位接线和 3,408 位完整窗口，`wrong` 和 `unresolved` 都必须为零。[分项结果和范围](../../../../docs/stage-194-eg4-union.md)。

## 如果新增位使原来的接法漏写怎么办？

以第三批为反例。对重做的独立核验附加 `--compare-prior "$p/union-native-3"`，要求布局与路由逐项不变、每个开关的原选项和值完整保留，且所有稿只增加同一个实际写 1 的物理位。逐稿读取上一批真实传输和一份针对该位单独翻转并修正帧校验的传输，两者均须在选源处失败。未通过这项核验不能以新增位来自同一网络为由直接拼入。

在新目录用扩展转向复测：

```bash
records=(--edge "$p/edge-prepare-1/private/extra.json"
         --aliases "$p/alias-resolved-1/witness.json"
         --targeted "$p/source-read-1/data/targeted.json"
         --turns "$p/edge-review-4/private/turns.json")
"${audit[@]}" --out "$p/union-prepare-4" prepare "${records[@]}"
"${audit[@]}" --out "$p/union-native-4" produce --prepared "$p/union-prepare-4"
"${audit[@]}" --out "$p/union-check-4" verify "${records[@]}" \
  --production "$p/union-native-4" --compare-prior "$p/union-native-3"
```

[修正后记录](evidence/78637016/report.json)的 `extension` 确认原 3,408 位不变，七稿各加一位，全部 2,429 位接线与 980 位非接线控制均相符。旧的 3,408 位版本仅作漏写反例。

## 接通后能否在同一图中切断一路并自动改走别路？

冻结基线 `53ebb8d91`。只试验后补的 15 个端点，沿用 3,409 位窗口、`d1bfd340` 和相同布点。筛选在 1…7 行列的逻辑区内、最多四跳、不同于原路径的完整替代路径。新中间线不能占用已有网或站点，不允许改端点、借用未验证的长线、改变逻辑或时钟。依次按跳数和物理名称选第一条能完整独立核实的路径；原路径和中间线需独占，以免误断共享分支。通过[同图走线](../network.md)中原校准提取局部出口，并与逐点有向图核对。所有新增候选须在原逻辑区码本中唯一，保留全部原备选。

- 同一编制包内先用原板约束交付，再禁用一个旧选择、恢复；改道之外的站点与各网实际接法必须不变，禁两路末端必须拒绝。不能靠重编制或重绑接收脚选路。
- 只在原生换路后，用隔离 TD 的普通入口重载同网对应接线，核对端点、完整路径、每个实际位和相对原稿所有主帧变化。删除被放弃的旧路径，旧字段必须确实退回空闲；不能用恢复后总数相同代替逐位核对。每次由独立读回程序按所选码反查到全部 88 脚和出口，再验证实际单元图与逻辑。TD 不参与原生生产。
- 改道与原来接法同时出现、漏写新增字段、恢复后字节不同都不能通过。若不能在本窗口原路和改道之间切换，保留原因，不改变 88 端点已验证的结果。

### 在许可主机复核同一张图的原路和改道

使用上一节的 `audit`、`records` 与 `p`，指定已获准使用的安装和许可目录。先对同一编制包做原生交付、禁用和恢复；核实确实改走准备的支路并保留全部实际原生输出后，再让 TD 重载这一份用户输入，独立比较。没有许可条件时不运行重载。通过批处理不代表通过 DRC。

```bash
"${audit[@]}" --out "$p/union-detour-2" detour --prepared "$p/union-prepare-4" "${records[@]}"
"${audit[@]}" --out "$p/union-reroute-1" reroute --prepared "$p/union-detour-2"
flock -x "$ARCHIVE/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode \
  --mode encode --td-root "$TD" --license-dir "$LICENSE_DIR" \
  --inputs "$p/union-detour-2/data" --out "$p/union-switch-td-1"
"${audit[@]}" --out "$p/union-reroute-check" compare "${records[@]}" \
  --prepared "$p/union-prepare-4" --baseline "$p/union-native-4" \
  --production "$p/union-reroute-1" --vendor "$p/union-switch-td-1"
```
