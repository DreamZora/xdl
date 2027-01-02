# 用真实分频灯的整棵片内时钟树复查换轨

2027-01-02 UTC · 起点 `ddc811fb`。不将双接收端的结果直接外推到整机。保留[原始 54 份校准](../tdroutes/tiles.md)中种子 1、默认设置的三份布线，先用[不执行 ECO 的重载](../tdroutes/README.md#仅复核传输不冒充-drc)确认能保持位置、原语、接线和 1,259 个主帧。用原批次对应的 ADC，不能用上次挂载后遗留的空文件。以实际用户 PNL、接脚和程序结果为准，复查不接实物。

1. 先只对三份原稿读入、写出并普通编码，比较 PNL 正文、PIP 数、全部时钟端点及完整负载。允许的归一化仅限已有[读回规则](../tdroutes/same.py)。某个原稿不符就不能用它做换轨对照。主目标 `yadan_blink/default-1` 的 14 个片内端点共用 10 个半块选择，另有 1 个输出垫时钟不得更改；其余两工程不替代这一稿。
2. 仅在此项通过后，核实所有待切换的目标都有到达该终端的 0 路原件。允许从同一半块的其他片取得经实测的上游通路，末段必须与原件同址同名；不得借用未观察过的导线、虚构未测中继。先复查 x3y1、x3y3 与 x15y8 的 0 路和 3 路，必要时以普通行为 RTL 采集单处控制；不从目标换轨的 TD 负载反推。
3. 用同一份 Xumi 工程观察 P34 到上述各个 CLK 的分配。保持输出垫的原时钟作为固定用户，不能在所有片内用户换轨时把公共路径提前释放。逐组移动同一半块的全部用户、同列的全部用户、两列、全体，再恢复。保持非时钟网、复位和控制不变。比较独立原生镜像的每个末级、共用地址、路径使用状态及所有主帧差分，报告真正的未覆盖字段。若不同连接导致其他网变化，单列失败。少接一个用户、复用错误轨号、同一半块分配两条轨、末用户释放错误都应能识别。这里只观察整机的时钟，不用额外接收器代替原始灯电路的控制、进位、普通接线或实际输出。

该试验属于第 194 阶段新增器件的局部生成。没有完整数据时不写启动流、不可烧写、不作时序或 DRC 签核。

**预期计数更正。** `7d8ba181` 在准备原件时止于 `clock count`，尚未重编码。重新逐项数原始接线：x15y8、x3y3、x3y2 各一，x2y3、x2y2、x3y1 各二，总数是 **9**，不是首段的 10。核对器改为同时检查上述九项的完整集合，仍须有全部 14 个片内端点和一个垫端点。

### 第一次 PNL 正文比较没有通过

[三份结果](evidence/2b6c2968/report.json)的全部主帧、时钟树和 PIP 数均未变，但 `INIT_LUT` 常量的十六进制标记由 `h` 改为 `H`，另有 `MACRO:` 属性值改成大写。不能据主帧无差异放宽原来的正文判据。继续分两层核实：

- 对原件到首轮输出，只允许上述两种单向格式转换。检查所有 MACRO 值转大写后一一对应，区分宏标签与实例名，不改实际引用、方程、位置、接线或实例名的大小写。另测数值变更、宏合并、连接名变化。
- 用首轮的用户 PNL 再次按原 ADC 读入写出，作为独立对照。只有本次按最初 `body` 规则直接比较无差异，且与初稿全部主帧相同，才用这组可往返的原件做物理变更。所有换轨稿均须满足初始 `body` 规则，不将第一次视作已通过。

[第二轮三份往返](evidence/a190ac49/report.json)均按原正文规则通过，三份主帧相同；两种拼写、错误合并、错值和错接名分别核对。用[前述目录](lanes.md)复查：

```bash
systems=(python3 -B -m experiments.stage197.tdclock.systems
         --pilot "$PILOT" --others "$OTHERS" --history "$HISTORY")
"${systems[@]}" --out "$PRIVATE/initial-plans"
"${encode[@]}" --inputs "$PRIVATE/initial-plans/inputs" --out "$PRIVATE/first-export"
"${systems[@]}" --reload "$PRIVATE/first-export" --out "$PRIVATE/formats"
"${encode[@]}" --inputs "$PRIVATE/formats/second" --out "$PRIVATE/stable"
"${systems[@]}" --reload "$PRIVATE/first-export" --stable "$PRIVATE/stable" --out "$PRIVATE/checked"
```

### 还需三份单处校准

x3y1、x3y3 都可直接放在 z1、z2。x15y8 仅 z1 有已观察到的第 3 路终端，改将配对端放在 x15y9z2，要求这两处同列在两轨上均有完整的六个共享位，与上次[同列结果](fanout.md)一致；否则停止。只使用 x15y8 的 M 入口，不为其 L 入口生成任何字段。输出垫用户固定在第 3 轨的左向公共分支，只计三列共同的五位，不写垫专用设置。其余各列与半块由实际活跃用户决定。

[三份控制各五次](evidence/7918faee/report.json)均为两条各六位的共享组和两个各四位的末级。沿用[异地控制](fanout.md)最后的 `lanes` 与 `encode` 命令，`remote` 改为 `divider`。单块预测在目标改动之前固定如下，若共享组实际交集不是 5 位则不采用：

| 切至第 0 轨的半块 | 变化的末级 | 第 0 轨新开 | 第 3 轨关断 | 相对原稿的总变位数 |
| --- | ---: | ---: | ---: | ---: |
| 无 | 0 | 0 | 0 | 0 |
| x2y2 M 的两个接收端 | 4 | 6 | 0 | 10 |
| x2 全列 | 16 | 6 | 1 | 23 |
| x2 和 x3 全列 | 32 | 7 | 2 | 41 |
| 全部片内时钟（另含 x15） | 36 | 8 | 3 | 47 |
| 恢复 | 0 | 0 | 0 | 0 |

### 物理端点及独立校验

程序 `11df2ab2` 来自 [Actions 53263409507](https://github.com/DreamZora/xumi/actions/runs/53263409507)。在 `2ee153ba` 先生成[六份](evidence/ab1ef618/inventory.json)原生镜像；用 `ab1ef618` 从字节恢复各个终端，再生成 TD 对照请求。命令从仓库根执行：

```bash
divider=(python3 -B -m experiments.stage197.tdclock.divider --kit "$KIT"
    --primary "$PRIVATE/split-load" --rest "$PRIVATE/next-load"
    --local "$PRIVATE/local-load" --divider "$PRIVATE/divider-load")
"${divider[@]}" generate --out "$PRIVATE/production"
sample=(--stable "$PRIVATE/stable" --history "$HISTORY" --production "$PRIVATE/production")
"${divider[@]}" routes "${sample[@]}" --out "$PRIVATE/route-samples"
"${encode[@]}" --inputs "$PRIVATE/route-samples/inputs" --out "$PRIVATE/route-load"
"${divider[@]}" audit "${sample[@]}" --reference "$PRIVATE/route-load" --out "$PRIVATE/route-check"
```

[`selected_zero`](evidence/ab1ef618/report.json) 是切至第 0 轨的实际端点数，不是写零的个数；`other_changes` 是两个完整变化集合的对称差。每个样本的 52 个绝对位值均对应受测时钟分配；不包括 P23 垫专有字段。P23 的目标和接入路线都必须与原始整机相同。
