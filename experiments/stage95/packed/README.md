# 现行编译器的补码端口检查

用纯 XDL 在乘法器和阈值判定器之间保存补码的来源。乘法器输入 X 是 W 位补码，
系数为 2 位补码，输出为 W+2 位全积。与同宽补码阈值比较，严格大于才通过。
另输出负号与原始位型。无状态，W 为正整数。W=3 时，7 与 1 的全积为 −1，
输出位型 31，但不通过阈值 0。故意改成显式无符号比较必须暴露该差异。

基线 `cedfa971`。对照组保持两模块层次和相同的符号判断，两个模块之间传 uint。
另一组在两侧就地声明同名同布局的单字段记录。预期同宽裸位串、另一记录、裸数、
未经拆包的大小比较与单侧改字段都拒绝。改成显式打包则允许；错误的解释由
独立整数判据检出。检查故障恢复、依赖重建、冷建对照和导出引脚。

对 W=1、3 穷举全部位型与阈值。另验非整字、65 和 129 位的极值与符号变化。
已知输入逐项核对解释器、Verilog、SystemVerilog、字级和门级 RTLIL 的综合前后行为，
比较通用组合单元、组合级数与状态位。超宽档固定 2 位系数。

## 复测

源文件与五组向量在 [examples/signed](../../../examples/signed/)。从仓库根运行，
使用 Python 3.11+、Icarus 12 和 Yosys 0.52。参数 `--compiler` 指定本次实际程序。

```sh
x=target/release/xdl
"$x" examples/signed/threshold.xdl --lib examples/signed/multiply.xdl --sim examples/signed/short.jsonl
python3 -m experiments.stage95.packed --compiler "$x" > target/packed.json
diff -u experiments/stage95/packed/results.json target/packed.json
```
