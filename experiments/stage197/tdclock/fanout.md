# 双寄存器移到异地后，共享干线是否仍按最后一个用户撤销？

2027-01-02 UTC · 基线 `8bc2edd5`。[同块两轨](lanes.md)已经得到三处切换时实际变化的四种字段集合。若两个终端分属两个位置，不能逐块复制主干。用[树上共用段、同位冲突和撤回风险](../../../docs/studies/pir-regressions.md)检验：共同使用的物理段是否等于两个位置的字段交集，同一轨在某处使用时是否只需置入该处的完整要求，同一轨全空才回到两处都闲置的观测状态。

1. 保持原 P34 同步双寄存器交叉对照、普通 RTL 与 `gate pack_seq_in_io off`，按实际 CLK 端点改变位置。仅用[原 54 份校准布局](../tdroutes/tiles.md)已经走到的相同终端取第 3 路。沿用 x2y3、x3y2、x19y30 的原校准，增加 x15y29、x17y8 两块，区分水平左右与垂直上下。另用 x2y2、x19y31 两处校准，查同列同行区内移动。每个位置用 z0、z2 或 z1、z2，按已有接收端决定。核实原稿从头到尾经 0 路，不强行把非预期路线改写成 0 路。原稿重新导出实体、位置、接线和所有主帧没有变化才可计入。
2. 先按每处四种选择和恢复对照，核对两个局部四位组与主干两个六位组。对 0 和 3 分别检查：换列、换方向、同列移动、两组都换的交集数和共同位置的极性。先把每个位的使用范围作为条件，不根据个数猜测它对应某根导线。用全部单块记录冻结模型后才采集异地传输。地址、物理接线、模型与安装材料不进入仓库。
3. 对 x2y3z1 → x2y2z2（同列）、x2y3z1 → x3y2z2（邻列）、x2y3z1 → x15y29z2（另一垂直方向）、x2y3z1 → x17y8z2（另一水平侧）、x2y3z1 → x19y30z2（两者都换）及 x19y30z1 → x19y31z2（右侧同列），各做原稿、首端、次端、双换、恢复五组。箭头仅表示两个接收端的位置，不是以第一个输出打第二个时钟。独立从各处校准产生同一器件图，按端口选择物理终端，以工程约束切换轨道。Xumi 不输入任何 TD 位流、局部目标位值或预置路线。两条支路不应被自动绑为同一轨。
4. 先固定原生输出，再检查 TD 同端点落位与重载接线。独立从字节解出轨号、干线共享状态与归属，再核对两个 CLK、D、Q、主帧差分与所有已知地址的绝对值。若原稿的外来支路使用了其他字段，单列影响，不能按差分正确宣称绝对值验证通过。缺干线、提前关断、遗漏最后一次关断、把相同地址算作两条独立资源、翻错一位但重算校验均须能区分。原生恢复要字节相同。以上是局部观察，不含完整器件、时序签核、烧写或板上时钟验证。

新增[四处同块校准](evidence/b5246815/local.json)均观察到 4、4、6、6 的四种分组。沿用[本机变量](lanes.md)，下列目录均须新建：

```bash
training=(--training "$PILOT" "$OTHERS" "$RESERVE" "$FRESH")
"${lanes[@]}" collect --group local "${td[@]}" --out "$PRIVATE/local"
prepare=(variants --initial "$PRIVATE/local" --fanout local "${training[@]}")
"${lanes[@]}" "${prepare[@]}" --out "$PRIVATE/local-moves"
"${encode[@]}" --inputs "$PRIVATE/local-moves/inputs" --out "$PRIVATE/local-load"
"${lanes[@]}" "${prepare[@]}" --transfers "$PRIVATE/local-load" --out "$PRIVATE/local-read"
```

用 [Actions 53263409507](https://github.com/DreamZora/xumi/actions/runs/53263409507) 的 `11df2ab2`，本机 `de3b1d3b` 先编制器件与生成全部 30 个原生结果。之后才采集分开位置的 TD 布局及轨号变化，最后用 `d28d91d6` 引入的检查器独立核对：

```bash
fanout=(python3 -B -m experiments.stage197.tdclock.fanout --kit "$KIT"
        --primary "$PRIVATE/split-load" --rest "$PRIVATE/next-load" --local "$PRIVATE/local-load")
"${fanout[@]}" --out "$PRIVATE/combined"
"${lanes[@]}" collect --group remote "${td[@]}" --out "$PRIVATE/remote"
move=(variants --initial "$PRIVATE/remote" --fanout remote "${training[@]}")
"${lanes[@]}" "${move[@]}" --out "$PRIVATE/remote-moves"
"${encode[@]}" --inputs "$PRIVATE/remote-moves/inputs" --out "$PRIVATE/remote-load"
"${lanes[@]}" "${move[@]}" --transfers "$PRIVATE/remote-load" --out "$PRIVATE/remote-read"
"${fanout[@]}" --compare "$PRIVATE/remote-load" "$PRIVATE/combined" --out "$PRIVATE/score"
```

[模型与交集](evidence/d28d91d6/model.json) · [重载、轨号、位值变化](evidence/d28d91d6/transfers.json) · [字节复核和故障](evidence/d28d91d6/report.json)。`absolute` 是两处声明的干线位并集和两组末级选择；另查七处支路其他干线位的值，不对其他未使用的末级选择作出推定。
