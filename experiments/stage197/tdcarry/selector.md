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
