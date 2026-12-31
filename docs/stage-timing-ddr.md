# P1　双沿接口预算与总线偏斜

**工程工具可以逐项核对双沿预算。原生总线偏斜在本版 OpenSTA 中不支持。** 若第二参考沿覆盖了第一沿，实测最差裕量从 +0.123957 ns 变成 +4.542978 ns，104 项要求却少了一半。建议把覆盖、数值是否匹配和裕量分开验收。

## 约束对象与边界

按[预登记](../experiments/constraints/ddr/README.md)使用[第十阶段](stage-10.md)的 [PipeAdd 工程](../examples/stage10/xumi.toml)。重跑 Xumi 事件、双输出及来源核验，由 Verilog 和字级 RTLIL 独立完成 Yosys 映射。每份核对 13 个寄存器的 Q、D 和顶层接线，运行 256 项加法检查。IHP SG13G2 典型角 1.20 V、25 °C，理想主钟 10 ns，参考沿为 0 和 5 ns。输入转换时间 0.1 ns，输出逐位负载 0.01～0.05 pF。无提取寄生。

这里 DDR 指外部延迟相对于两个时钟沿给定。内部算术流水仍然只用上升沿。试验验证接口约束，不证明每半周期能收发一笔数据，也未验证 DDR 原语、板级走线或厂商工具。按[时序分层](architecture.md#时序与器件扩展路线)保留在工程工具中，未修改 Rust 语言或目标包。

- [原始预算](../examples/stage10/ports.xumt)经 Timing IR 给出上升参考沿和数据上升的基值。输入最早和最晚为 100、200 ps，输出为 −50、150 ps。直接再传[下降沿声明](../experiments/constraints/ddr/duplicate.xumt)得到 `E_TIMING_CONFLICT`，当前单沿限定仍然有效。
- [板级对照](../experiments/constraints/ddr/board.toml)将参考沿改为下降时，输入、输出分别加 21、16 ps。数据下降再分别加 3、2 ps。四种组合各有 min、max。两条 4 位输入和一条 5 位输出共 13 位，每位 8 项。负的输出最早值保留原符号。
- [生成器](../experiments/constraints/ddr/ports.py)用 `-clock_fall` 区分参考沿，用 `-rise`、`-fall` 区分数据转换，用 `-add_delay` 追加。[工具探针](../experiments/constraints/ddr/probe.tcl)通过 `write_sdc` 回读，再按独立端点枚举 min 和 max。每端点上限 32 条，达到上限即停止验收，当前完整结果每端点仅 8 条。不能依赖只返回最差路径的默认查询。
- [核对器](../experiments/constraints/ddr/analyze.py)从路径正文读取物理引脚、数据转换、时钟参考沿、发射与接收周期、外部延迟和裕量。逐条比对[回写 SDC](../experiments/constraints/ddr/evidence/both.effective)及[路径原文](../experiments/constraints/ddr/evidence/both.log)。输出延迟从外部参考时刻扣除。按报告六位小数处理时间，算术复核容许 2 fs 的显示舍入。

## 从执行结果识别漏项

两条路径独立重建后结论一致，表中每行按单份映射计。明细见 [Verilog](../experiments/constraints/ddr/evidence/v.tsv)、[RTLIL](../experiments/constraints/ddr/evidence/rtlil.tsv) 与[场景摘要](../experiments/constraints/ddr/evidence/report.json)。

| 场景 | 回写 / 观测 / 预算正确 | 最差裕量 ns | 结论 |
| --- | ---: | ---: | --- |
| 按两沿追加 | 104 / 104 / 104 | +0.123957 | 全部满足 |
| 下降参考沿漏追加选项 | 52 / 52 / 52 | +4.542978 | [回写只剩下降沿](../experiments/constraints/ddr/evidence/overwrite.effective) |
| sum[4] 漏下降参考沿的数据下降 | 102 / 102 / 102 | +0.123957 | 同一转换缺最小、最大两项 |
| rhs[2] 最大值写错参考沿 | 103 / 103 / 102 | +0.123957 | 原上升沿 200 ps 被 221 ps 覆盖，另缺下降参考沿一项 |
| sum[1] 最小值反号 | 104 / 104 / 103 | +0.123957 | −48 ps 变成 +48 ps，数量不变 |
| 单独收紧 sum[4] 上升参考、上升数据的保持要求 | 104 / 104 / 104 | −0.608978 | −900 ps 已生效，产生 1 项保持违例 |

## 总线偏斜

OpenSTA 2.0.17 的 `info commands set_bus_skew` 返回空。实际执行该命令，工具报 `invalid command name` 且进程退出码为 0。该项记为不支持，不能据此宣称偏斜约束已生效。

另以相同上升发射沿的 5 个 total 位到对应输出为观测组。按路径到达时间减去发射时刻，剔除整周期偏移，保留时钟至 Q 延迟、转换差异和负载。两种外部参考沿算出的相对到达应一致。对不同位分别选最早和最晚，枚举 5×4 对有向位组合及 2×2 种数据转换。80 项中最大间隔来自 sum[0] 下降的 171.957 ps 与 sum[4] 上升的 291.022 ps，差 **119.065 ps**。外部判据满足 1 ns，违反 1 ps。漏位、重复位、等量换错对象、缺转换记录均拒绝。只用了单角映射边界的最坏组合，未证明物理偏斜、跨角组合或真实协议下这些转换必然同时发生。

## 复测

Python 3.11+，XDL 0.6.0，Yosys 0.52 与同版 yosys-abc，Icarus 12，OpenSTA 2.0.17。按[IHP 准备步骤](../experiments/sta_probe/ihp/README.md#复现)设置 `libs` 并核对三份库摘要，本实验只分析典型角。离线测试使用 Python 标准库。

```sh
python3 -m unittest discover -s experiments/constraints/ddr -t .
cargo build --locked --release
python3 -m experiments.constraints.ddr --libs "$libs" --compare
```

每次创建独立 `target/constraints/ddr/run-*/project/{v,rtlil}/`，保存 SDC、Tcl、回写、完整日志、映射与函数测试。在同一目录可直接执行 `sta -no_init -no_splash -exit both.tcl`。报告按场景、约束、映射、库、板级数据及探针摘要绑定。加 `--compare` 时复核归档，允许 Xumi 构建自身摘要不同，其余输入、产物和路径结果必须相同。
