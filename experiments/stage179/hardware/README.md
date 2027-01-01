# 对照手写通路与生成通路的硬件

在完整 Git 检出根使用本次提交构建的 `xumi`。安装[无板卡台架](../../through172/physical/README.md)中的依赖，传入**不存在**的输出目录。宿主 Python 只生成独立预期、组织工具和检查结果；Xumi 在没有仓库和 Python 的沙箱内运行。

```sh
python3 -B -m experiments.stage179.hardware "$XUMI" "$RUNNER_TEMP/evidence/stage179"
```

默认同时处理两对，可用 `--jobs 4`。四对分别是[采集帧](../frame/plan.md)的 14、16 位样本和[分段写回](../writeback/plan.md)的 4、5 位票号。同一对要求手写、生成的时钟日历、引脚、输入和预期一致；写回的两档连外部数据也保持不变，实际回传的票号高位必须能区分它们。

按[既定判据](plan.md)，`report.json` 的 `pairs` 按工程和宽度分组：

- `hand`、`generated` 的 `generic` 含 SV、Verilog、字级 RTLIL 与门级 RTLIL 的扁平单比特成本；每种都经[综合前后对照](../../stage132/score/hardware.py)。除首个复位沿前，所有观测按独立预期逐位比较。
- `mapped` 为普通 SV 经 Yosys 映射到 HX8K 的原语数。`routes` 分别列种子 1、7、41 的物理单元、按时钟统计的寄存器、建立检查和实际回放次数。`generated_minus_hand` 列出同档差值。路径单位为 ns；同域建立目标为 50 MHz。只允许直接引脚与可逐脚检查的 LC 状态；若改用硬块，须先单独核对其模型与时序端点。
- 各设计的 `hx8k/<种子>/` 中保留 `pins.bin`、`timing.json`、`timing.sdf`、`placed.trace` 和 `decoded.trace`。位流反解使用解包得到的 ASC 与引脚表，不借用布线网表。采集生成版在种子 1 另存交换两根授权脚的 `swapped.pcf`，`receiver` 记录首差与恢复后重放数。

已布线的数字行为和同域建立估计不能替代保持、外部 I/O、恢复移除和跨域可靠性分析。实板烧写、上电和电气行为不在本次条件内，均列 `not_run`。
