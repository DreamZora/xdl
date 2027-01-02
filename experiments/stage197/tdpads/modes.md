# P23 占用与未解释选择：从相关到单因素检查

2027-01-02 UTC · 基线 `6bbf208b5` · [原有 18 位](README.md) · [分支接线](input-paths.md) · [合包](../tdcarry/connected/README.md) · [上游失效条件](../../../docs/studies/pir-regressions.md)。原 234 份布局的比较中，有六个位置与 P23 的 140 次占用一致。但在两种灯里，位置、方向、三态、LVCMOS33、时钟、寄存器和驱动同时出现。相关不能证明哪一项使某位为一。原手写、导出和串口布局用于发现问题，不充当新盲测。

- 只用手写灯及另外的最小普通 HDL 工程做校准。按普通 TD 入口试 P23 的输出寄存器、时钟及控制的信号选择、三态、驱动和输入缓冲属性；比较原始接线在 PNL 单改、组合以及恢复后是否保留。固定位仅在新训练独自得出可归属的差异后收录，拒绝未知值、受影响但无法归属的其他位置。未改变的位和未重现的候选都列出。输出脚实际借表、共用配置、多个字段一起改变按[既有反例](../../../docs/stage-194-eg4-modes.md)分别判断，不能由一个 PIP 的名字单独推算。
- 保持 LVCMOS33，不改变硬件。试不同脚位的简单输出、带与不带寄存器与使能的输出，并核对实际落在 P23 的模式。未能通过 DRC 或正常读回的项不用于生成。只在相同模式、同位置、有效输入都匹配时将可重现的选择归于该站点。若无法分离多项，只记录整组适用条件。不能由某个时刻输出电平、未观测的位置或统计特征推断硬件默认值。
- 先冻结单改的差集及极性，另用导出灯对应的独立单改和联合对照验证。之后才核对是否和观察到的六处相交。沿用 Actions `b8f04b7f`、`connected-9` 基准，向既有 schema 2 追加数据。原生生成和 TD 独立读取隔离，原七稿保留同样电路、实际位置和连接，逐位比较预测字段、全主帧变化和恢复；错写、缺写、另处抄一、冲突、反相均须检出。受测字段以外的遗漏、电气、时序、真实下载仍分别记录。原件仅保存在授权主机。

## 单因素采集

A 是含有原件的私有 through197 目录。使用 Linux、bubblewrap、Python 3.11+、Bash。TD 和 LICENSE_DIR 分别为许可内的 TD 2026.2_SP1 安装和许可目录，只在本机隔离使用，CPU3。P 设在归档下的 `tdpads`，输出均使用新名称。

```bash
export ARCHIVE="$A" TD LICENSE_DIR
P="$A/tdpads"
probe=(taskset -c 3 python3 -B -m experiments.stage197.tdpads.modes --archive "$A")
"${probe[@]}" prepare --out "$P/mode-in"
bash experiments/stage197/tdpads/capture.sh "$P/mode-in" "$P/mode-out"
"${probe[@]}" learn --sample "$P/mode-out" --out "$P/mode-read"
```

重载时不放宽接线、属性和完整帧校验。即使 TD 拒绝某稿，采集脚本仍保留它的退出码并继续其余稿，最终返回非零；`learn` 逐条列出拒绝或实际变化。
