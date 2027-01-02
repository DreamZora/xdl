# 同一根 P34 换全局时钟通道

2027-01-02 UTC · 基线 `95010aba`。在 [156 份整机和 40 份单站点时钟](../../../docs/stage-194-eg4-clock.md#4406-个端点名称带-clk-的线也能传数据)中，当 TD 使用第 3 路而不是第 0 路时，是什么字段在变？目前两组的电路不同，不能直接比较。沿用[时钟极性、相同频率与真实硬件来源](../../../docs/studies/pir-regressions.md)及[重载 DRC 的限制](../tdroutes/README.md#仅复核传输不冒充-drc)。

- 固定物理双寄存器，位置为 x2y3、x3y2、x19y30 的四个片内站点，均已在原 54 份许可对照的实际时钟网中见到第 3 路分配。每份用 0、63 两组控制。仅取先前第一组的 x2y3z0、0 试重载；先证明不动路线可完整恢复主帧，才能使用差分。不拼接位流。
- 从实际 P34 到同一片 CLK 的连通路径，包括共同前缀、时钟脊、区域和叶子。原始双寄存器由 TD 自行放置和布线。若为第 0 路，从 54 份校准的实际同一终端找出已见第 3 路路径，只换 PNL 的物理导体，不改原语、逻辑 `global_clk`、端点、任何其他网或属性。保留同一份原 ADC，仍按 TD 正常读入、写出 PNL 和 bitgen 验证。缺少唯一路线、与别的网冲突、工具改线或未能恢复时保留失败。这里只核实生成的数据，不把 PNL 重载计作 DRC、STA 或上板。
- 比较 1,259 个主帧的全部位值、接脚和模式；两种控制下必须是同一位置的同一组变化。跨坐标核对哪些变化只与时钟树上游相关，哪些随块移动，哪些与片号或半块有关。用单站点的真实时钟控制验证改变沿仍只影响原先六个位。若发现可分离的选择，冻结后再选新位置检验其他布局；不把未知外围置零当作已测设置。

## 第一次只重载、不换轨

按[既有 TD 传输入口](../tdroutes/README.md#复跑投影和同路径对照)使用 Bash，`PRIVATE` 是新的私有目标目录，`PILOT` 等为原 54 份布局。校准依赖与[接线分组](../tdroutes/tiles.md)一致：

```bash
lanes=(python3 -B -m experiments.stage197.tdclock.lanes)
old=(--initial "$PRIVATE/initial" --training "$PILOT" "$OTHERS" "$RESERVE" "$FRESH")
"${lanes[@]}" collect --group initial "${td[@]}" --out "$PRIVATE/initial"
"${encode[@]}" --inputs "$PRIVATE/initial/x2y3z0/0/td/design.pnl" --out "$PRIVATE/reload"
"${lanes[@]}" check "${old[@]}" --transfers "$PRIVATE/reload" --out "$PRIVATE/first-read"
```

[首次失败](evidence/9fdb0c4f/report.json)：12 段时钟接线相同，1,259 帧变化为零，但同一缓冲器在重新导出时从位置内的偏移 2 移到 0。此处未通过完整原件检查。不能因位值一致就从接口中删掉位置要求。下一次将时钟缓冲器的位置明确写入 ADC 后先检查原件能否往返；如不行，另以同一缓冲端点的显式物理约束从合成开始重做对照。任一项仍不满足，不进入换轨判定。
