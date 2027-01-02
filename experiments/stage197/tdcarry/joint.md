# 在一个包内同时改表、改钟、改初值

2027-01-02 UTC · 起点 `88569578`，候选程序 [`40bc903a`](https://github.com/DreamZora/xumi/actions/runs/53276964601)。前述[分频反馈](README.md)、[寄存器取数](selector.md)、[普通布线](../tdroutes/divider/README.md)和[焊盘](../tdpads/README.md)各自用了不同观察包，不能把各自命中相加当成一次完整核实。按[共享位争用与索引错误反例](../../../docs/studies/pir-regressions.md)，要求一次原生交付能恢复同样端口、驱动、采样行为和逐位变化。只接入已查明的已知连线；缺项不补零冒充正确，也不用厂商外围。TD 重载不等同于重新放置、布线、检查电气或实板。

- 以最先核实的 57 个普通接收脚和 130 个实际有向开关为准，保留额外 91 条可选开关。控制和逻辑合计 936 位，其中 16 位改为实际生成的真值行，取数增加 26 位，三脚默认选择增加 18 位，数据路径增加 1,307 位。必须证明它们两两不交，且和同一次独立传输相符，才报告 2,287 位。已知数据脚中尚有 31 个只在观察边界上检查。实际计数器只接受符合清零接线的 KEY。
- 同一编制包、同一份[源码](divider.xum)。原稿 KEY=3、INIT=0；仅改 KEY=0；再把 14 个片内时钟全部切到另一轨而垫不动；再把复位改为 4,194,305；接着保持这两项把 KEY 改成 1；撤回时钟与复位，保留 KEY=1；全部恢复。对各稿预期相对原稿的主帧变位数为 0、2、49、51、51、2、0。检查变化集合而不只核对数量。新组合以相同接线的自有用户方程交由 TD 单独重载，不可从 TD 输出反推写值。第一次改表前，已有的原稿放置与恢复对照不算新样本。
- 绝对位置与整帧差分分开查；从实发字节恢复所用普通通路、表值、输入选择及垫控制，与参考工程的入口约束和实际单元图对账。对比两种灯值与全部 23 位计数；故意把一个字段和另一个组重叠、禁用一路全部前驱、破坏带合法校验的选择码和改错终值，要求定位后恢复原字节。接线或模式仍有部分来自 PNL，不据此推定完成全片反解。

## 原候选与扩展接线

`40bc903a` 通过带独立反相输出的用例，但在接线合并之前即不能交付[可编程比较表](../../stage187/logic/scarce.md#多个反馈输出同时使用同一条件)。保留该失败，在可直接从状态取数的候选上先按前述 57 端点验收，再同条件换为[带直通子表和独立来源校准的 73 端点](../../../docs/stage-194-eg4-divider-routing.md#340-种接法复查后为什么只有两个新端点)。原有 57 条路径必须全部保留。后者预期 185 个实际选择、126 个备选、1,947 个路由位，加入 980 个其余位置后应为 2,927 处。两组必须分别由原生工具交付，逐项读回和比较；不从包内声明数量推断已写或已通。变化位置和拒绝条件不变。

## 在隔离环境复跑

KIT 为 [Actions 53278589939](https://github.com/DreamZora/xumi/actions/runs/53278589939) 的 `d1bfd340`；固定原始输入用 [ARCHIVE](../tdroutes/divider/README.md#在授权的-td-对照主机复查)。SELECTORS 指向[取数对照](selector.md)的 `model-input/model/divider`。PADS 指向[焊盘包](../tdpads/README.md)的 `production/model/default`。EDITABLE 为[比较表](README.md#复跑参数修改)中 `current`；从其中只读训练标号和 `model/normal.toml`。PILOT 和 EXPANDED 指向[首个及最后一个路由包](../tdroutes/divider/README.md)的 `data`，VERIFIED 为同一批的来源复核输出。MOVES、EDITS、ADC、FIRST、TD 和 LICENSE_DIR 沿用[分频对照](README.md)。NEW 为空的私有目录，路径均为绝对路径。

```bash
joint=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.joint)
"${joint[@]}" --out "$NEW/data" join --editable "$EDITABLE" --selectors "$SELECTORS" \
    --pads "$PADS" --pilot "$PILOT" --expanded "$EXPANDED"
"${joint[@]}" --out "$NEW/native" produce --prepared "$NEW/data" --kit "$KIT"
"${joint[@]}" --out "$NEW/plans" controls --moves "$MOVES" --edits "$EDITS" \
    --adc "$ADC" --production "$NEW/native"
taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
    --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$NEW/plans/inputs" --out "$NEW/loaded"
"${joint[@]}" --out "$NEW/read" audit --archive "$ARCHIVE" --production "$NEW/native" \
    --vendor "$NEW/loaded" --extended "$VERIFIED" --reference "$NEW/plans/inputs" \
    --selectors "$SELECTORS" --first "$FIRST"
```

先查 `native/status.json` 的拒绝和实际交付，再查 `read/report.json` 的原始与扩展接线。七稿使用同一个物理拓扑，原生工具可以选择不同位置和连线，但不能用换线后的结果证明旧线路的字段正确。
