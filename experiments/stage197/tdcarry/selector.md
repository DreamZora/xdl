# 读取寄存器前的真实选择位

2027-01-02 UTC · 起点 `fc6c9786`。[上一轮 936 个绝对值](../../../docs/stage-194-eg4-carry.md)中，计数寄存器的 MI 或 F 选择来自报告，不能直接由镜像核对。[上游遗漏模式与错误绑定风险](../../../docs/studies/pir-regressions.md)要求同时检查选择码、被接入的实际来源与独立行为。本次不改变时钟、异步释放或边沿，先孤立这个缺口。许可内断网 TD 2026.2_SP1，EG4S20NG88/NA，沿用[现成双位控制](../tdclock/fixtures.py)和[同接线重编码](../tdroutes/reencode.py)。

1. 用 x1y56 的两片 M 和两片 L，原稿两位均从 MI 采样，逐一只切到 F，同一份用户 PNL 保持零表、两条 MI、原时钟与控制。每个位置有原、仅低、仅高、同时、撤回五稿。先核对重载前后的属性与有序接线，用绝对读值记录极性，同片两个控制必须互不干扰、不同片不能混用。只用无改动、两个单改推断；联合与撤回复查。这里测的是字段的编码，不能视为两条输入路径均被网表优化器保留。
2. 按既有位置模型平移到不同列和跨时钟脊的 x38y4，四处各用原、仅低、仅高、同时、撤回验证。每个预测位置的**绝对值**、1,259 个主帧负载中相对原稿的完整差集均要吻合。若实际变化不是每个选择一位、不同位发生耦合或原接线不保留，则单列偏差，不把相关位推为同一开关。另在两份实际灯的各 26 个片内状态上预测，区分普通与 RIPPLE 中的 MI；未启用的寄存位置不外推。
3. 只有可用预测才能接入同一份分频器包。按[目标工程原来选择](feedback.md)，两级释放取 MI、片内灯取 F，计数中 12 位 MI，11 位 F；共 14 个 MI 和 12 个 F。对原十稿要求 26 个选择位与前 936 个字段互斥，全部值及主帧差集匹配，故意改极性、交换两脚、改另一片或漏报声明须拒绝；重算 CRC 后读回仍须查出错误。恢复后重复核对。所有交付仅为有限字段和数字行为，无实板或时序结论。

## 起始采集

FIRST 和 REMOTE 为[原双位试验](../tdclock/README.md)的 `first-92ccea09`、`test-92ccea09` 目录。用已有私有空目录 NEW。只用许可内同机的普通 `read_pnl`、`read_adc`、`write_pnl` 和 `bitgen`，独立的工作目录不接硬件。

```bash
probe=(taskset -c 3 python3 -B -m experiments.stage197.tdcarry.select_input)
"${probe[@]}" --out "$NEW/source" inputs --first "$FIRST" --remote "$REMOTE"
for label in training test; do
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$NEW/source/$label" --out "$NEW/$label"
done
```

### 首次重载不能作为放置未变的证据

`feef31d5` 生成的训练与跨列两组均完成全部五稿，`ec05040d` 核对每组内差集为 0、1、1、2、0，八处共 80 个绝对值相符。原始位置对照还有一处[已见问题](../tdclock/lanes.md#位置约束未解决重载)：每组的显式 GCLK 从原位置 2 变成 0。此处保留首次重载为失败，不把彼此相同当成与重载前相同，也不据此推断全局缓冲的实际硬件。

另用每组已重新导出的无编辑稿，再做全部原、低、高、双、恢复五稿，严格按这个输入查公开属性、位置、全部有序接线与未改动的主帧。要与第一轮的选择地址和极性一致，且在两份无单独 GCLK 声明的灯电路中逐位复查，才继续使用这些选择字段。若不能稳定重载则不使用该组。

## 稳定输入、原生投影和同机读回

将 [936 位试验](README.md#原生投影与独立检查)的原生编制前目录 `trained/model/divider` 记作 PART，原来含两个设计的 `produced` 记作 DELIVERY。其余变量沿用前一轮，仍取 [Actions 的 10315696](https://github.com/DreamZora/xumi/actions/runs/53271304150)。用原 40 稿中八份无编辑重载作为输入，不能把原始未重载的对照替换掉：

```bash
"${probe[@]}" --out "$NEW/second" repeat --first "$NEW/training" --remote "$NEW/test" --initial "$NEW/source"
for label in training test; do
    taskset -c 3 python3 -B -m experiments.stage197.tdroutes.reencode --mode encode \
        --td-root "$TD" --license-dir "$LICENSE_DIR" --inputs "$NEW/second/$label" --out "$NEW/second-$label"
done
evidence=(--original "$D" --fields "$FIELDS" --hand "$HAND" --training "$NEW/second-training" \
    --test "$NEW/second-test" --initial-training "$NEW/training" --initial-test "$NEW/test")
"${probe[@]}" --out "$NEW/model-input" model "${evidence[@]}" --part "$PART"
"${probe[@]}" --out "$NEW/generated" produce --kit "$KIT" --models "$NEW/model-input"
"${probe[@]}" --out "$NEW/verified" read "${evidence[@]}" --production "$NEW/generated" \
    --moves "$MOVES" --edits "$EDITS" --first-delivery "$DELIVERY"
```

每一对 PNL 从版本行到文件末尾必须相同，另比对两组全部负载。生产只接收生成的包、约束和分频器源码；核对才读取目标灯的 TD 镜像。每个输入选项用站点的固定写位声明。只验所用接法，不能把这种收缩接线称为任意模式自动推断。
