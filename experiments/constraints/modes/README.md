# P2　多模式多角联合分析探针

[预登记与结论](../../../docs/stage-timing-modes.md) · [每次 OpenSTA 运行的身份、覆盖和反例](evidence/report.json) · [外部工具原始耗时](times.json)

从仓库根执行。离线检查使用 Python 标准库，复测另需 Rust、Icarus 12、Yosys 0.52 及对应的 `yosys-abc`、OpenSTA 2.0.17。采用 Python 3.14.4。三份 Liberty 按[第十阶段相同的步骤](../../sta_probe/ihp/README.md#复现)取得，`libs` 为存放三份文件的目录。

```sh
python3 -m unittest discover -s experiments/constraints/modes -t .
cargo build --locked --release --bin xumi
python3 -m experiments.constraints.modes --compiler target/release/xumi --libs "$libs" --compare
```

- [构建](setup.py)复用第十阶段网表绑定和功能测试。三个时序场景各取单独的 Timing IR。[契约](./__init__.py)固定两工作模式和三角的笛卡尔积，控制组不计入 492 项。
- [原生 Tcl](measure.tcl)用 `define_corners` 和 `read_liberty -corner` 一次读三库，逐角对每一对调用 `find_timing_paths` 与 `report_checks`。[读回](measure.py)用实际角、起止引脚、有效沿、最小和最大预算、到达与要求时间核对每项。另做独立进程、颠倒角加载顺序和省略角选择。
- [汇总](analysis.py)按逻辑起止对和检查种类保留最差场景与并列项。[反例](faults.py)检查漏项、重复、错配库、场景和陈旧报告。故障场景与正常覆盖分列。正常矩阵含真实违例，命令成功表示复现实验判据。
- 每次生成独立的 `target/timing-modes/run-*/`。其 `design/{v,rtlil}/` 下的 `*.log` 是 OpenSTA 全文，可进入对应实现目录执行 `sta -no_init -no_splash -exit speed-forward.tcl` 重放。归档仅保存每次运行的 Tcl、实际 SDC 和原始日志摘要、输入与绑定、完整时间表、两种违例的代表性全文和网表。`--compare` 比较所有归档证据，仅忽略 Rust 二进制摘要变化。运行时长单独记录在运行目录的 `times.json`，不参与一致性比较。
- 离线检查复算各场景、最差表与故障，核对两份独立第十阶段归档的同场景数值。离线模式不重新调用 STA，不复核未归档的所有原始日志。
