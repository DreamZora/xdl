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

## 最小对照的额外预期

在同名普通 HDL 上只改 y 的 P23 / P27 位置。两种静态电平分别比较；再试组合、三态、寄存、带使能异步复位输出。保留原理相同而实际接线不同的多对证据，不允许由单次换脚的全部差集推断焊盘码。只认每个测量对照中实际连接至同一引脚且位值稳定的交集。先分开动态模式、时钟、使能和多种数据路径，再考察同址 PNL 单改证据。将缺省输出与未占用或高阻区分；观察中不关心的输入不得推断为直接连接。若没有实际变化或同一控制下出现额外变化，保留否定结果。

普通最小工程每次从 RTL 读入、重新放置和布线，命令如下。每个实例的 `sample.json` 单独记录输入约束、实际程序和返回码。

```bash
flock -x "$A/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdpads.static \
   --td-root "$TD" --license-dir "$LICENSE_DIR" --out "$P/static"
```

## 单改与第一批低成本换脚

手写灯原 P23 的复位输入为反相，导出灯原稿则为正向。将复位来源改为常量时，只有手写灯应额外改变已有的反相位。输出时钟选择改成常量的手写稿没有改变主帧，不能按时钟是否接入增加定义。第一次最小工程的两组时序电路没有约束，TD 报 TMST-7700，且寄存器被吸收入输入垫而不是输出垫，四份均排除。转用没有该警告的八份普通组合输出，保留各自的真实输入、位置、路由和帧校验。

```bash
"${probe[@]}" candidate --static "$P/static" --sample "$P/mode-read" --out "$P/candidate"
```

在高电平输出 P23 与 P27 的独立工程中，只有一个输出焊盘且没有路由，均有九个置一位，其中 P23 这份独有七位。P23 的七个特有位全部在低电平与直通输入工程重现，四位已由原声明覆盖，一位由这次三态选择解释，余下两位在双向模式也为一。再将 P23 与 P27 分别作为输入，由 P28 驱动同一接线的终点，与只有 P28 输出的对照区分输入、输出和未使用。以相同工程再变组合方程核对。区分不了的位只计为受测的整组设置，不推断独立物理含义。

## 候选冻结

本轮的具体候选仅在授权主机保留。预期原始正向焊盘有 10 个需追加的位置，其中六位为一、四位为零。输出寄存器使用两个耦合位，复位由外部输入驱动时另有一位，使用使能脚而不是选择常开的值为零。常开输出与固定高阻相差一位。驱动 16、钳位、下拉单改分别有一个需补的零位；驱动 2 的变化都在现有字段内。另两位仅以实测换脚的共同响应预测。手写灯单改的反相位不应计作新增。

另取导出灯同一接线单改并组合：旁路、输出高阻、使能常开、复位常关、三项电气一同修改；再验非反相基准下仅关闭复位、旁路和不接使能/复位的组合，以及所有独立改变同用和恢复。全主帧变化必须与单改组合的预测逐位一致。原合包 `connected-9` 占 4,205 处，预计追加到 4,215 处，七稿各余 43 个未解释的一。使用 `audit_expansion` 核对新旧图、冲突、旧接线未变和实际显式写入；不允许用目标镜像筛候选。若预期未通过，逐个追查。

```bash
"${probe[@]}" controls --out "$P/mode-controls"
bash experiments/stage197/tdpads/capture.sh "$P/mode-controls" "$P/mode-reference"
flock -x "$A/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdpads.static \
    --inputs --td-root "$TD" --license-dir "$LICENSE_DIR" --out "$P/mode-input"
"${probe[@]}" confirm --out "$P/activation" --sample "$P/mode-reference" \
    --static "$P/mode-input" --trained "$P/mode-read" --candidate "$P/candidate"
```

### 用组合前级使寄存器不再移到输入垫

初稿的四个带时钟工程实际都在 P2 输入端采样，P23、P27 的输出端没有寄存器。保留原诊断。另用两个独立输入的异或作为 D，约束时钟 41.666666 ns，再验有无使能与复位。只有实际 `DO_DFFMODE=FF` 且不含时序约束告警时才可检验 P23 端寄存器的预测。单独预测五种输入和空脚负控时，两位输出共同响应均为零；P23 普通输出和三态控制两位为一。若只使用带时钟工程却未见输出寄存器，不能用它证明控制位。

```bash
flock -x "$A/.td-session.lock" taskset -c 3 python3 -B -m experiments.stage197.tdpads.static \
    --clocked --td-root "$TD" --license-dir "$LICENSE_DIR" --out "$P/mode-clock"
taskset -c 3 python3 -B -m experiments.stage197.tdpads.activate --archive "$A" \
    --activation "$P/activation" --candidate "$P/candidate" --clocked "$P/mode-clock" \
    --out "$P/window"
```

最后一步使用 [Actions 53313691404](https://github.com/DreamZora/xumi/actions/runs/53313691404) 的 `eg4-53313691404` 程序与对应修订的三脚源码，另需 `tdcarry/connected-9`、`tdcarry/join-td-1`、`tdcarry/modes-outside-1/data/cross.json` 以及[原双位控制](README.md)的 `tdpads/training/model/fields.json`。手写灯和导出灯来源分别是 `tdroutes/clk-full-id-2/hand_blink/td` 与 `tdcarry/join-td-1/base/td` 的稳定 PNL 及对应默认种子 1 的 ADC。生产后才在核对进程挂载余位清单和 TD 交付。检查 `window/report.json`，新增组按 `activation/data/extra.json` 的 `站点名 → [[地址, 值], …]` 交接，私有位置和原码不公开。`P23` 为垫内寄存器，`led` 为普通输出；不能把未选择的站点视为实际写入。
