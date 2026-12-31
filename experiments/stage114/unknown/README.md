# 数组读取能否保留已知位

[原生读取](../pick_2d.xum)对每一维检查下标。以 1×3 个一位字为例：输入为 `words=011`、`row=0` 和 `col=0x`，可能选中第 0 或第 1 个字，二者都合法且为 1。此时 `value` 和 `valid` 都应为 1。只把数据换成 `001`，`value` 必须为 X，`valid` 仍为 1。

[检查程序](__main__.py)复用[第 105 阶段的独立判据](../../stage105/unknown/README.md)，对坐标的所有二态补全逐位求交集。越界读的值为零且无效。输入位可为 0、1、X，不驱动高阻。解释器通过[未初始化寄存器](../../stage105/unknown/probe.xum)注入 X，保持时钟为低，用 `--events --known-bits` 逐位检查。硬件路径直接驱动待测模块，不综合寄存器探针。Verilog、SystemVerilog、字级和门级 RTLIL 各核对综合前与 Yosys 通用综合后的逐位结果。错误的已知位和不必要的未知位都算失败。

从仓库根运行，使用支持原生数组的默认 release、Python 3.11+、Icarus 和 Yosys：

```sh
python3 -m experiments.stage114.unknown --compiler target/release/xumi > target/array-unknown.json
```

[七档结果](results.json)：23,733 组输入中 22,869 组含 X。11,893 组坐标一定合法，3,466 组一定非法，8,374 组取决于未知位的实际值。本次使用 Icarus 12.0 与 Yosys 0.52。九条路径的 `extra_unknown_rows` 为空，表示两项输出都与逐位判据一致。与第 105 阶段已归档的[两级选择器](../../stage105/unknown/results.json)得到相同的已知位范围。这里没有重新计入第 105 阶段的测试，也没有测量器件库或布线后的未知位行为。
