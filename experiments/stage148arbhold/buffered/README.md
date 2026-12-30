# 多探头合帧独立验证

[预登记](PLAN.md)后先封存[显式寄存器版](plain/spectrum.xdl)、[队列预期与故障注入](check.py)
和[第四轮公开输入](edit.jsonl)。从仓库根运行，前两项依次为普通程序、静态 ORC 程序：

```sh
d=experiments/stage148arbhold/buffered
python3 "$d/check.py" "$xdl" "$jit" plain
```

开发验证依赖 Python 3.10+ 标准库、Icarus Verilog 12 和 Yosys 0.52（含 ABC）。
XDL 禁止把同步复位用作数据（`E_RESET`），因此把同一根高有效复位线分接至 `rst` 和
`isolate`；前者清槽，后者屏蔽输出。向量与 RTL 测试台都这样接线，不能把两脚独立驱动。

解释与 ORC 分别检查每拍的 `before` 和 `expect`。首次复位的 `before` 在隐式沿引擎为
`null`，四种硬件输出在首沿前也要为零。两种 RTL 分开用 `-g2012`、`-g2005` 解析；
两级直出网表用 Yosys 读入后转存 Verilog，四份分别回放同一独立队列预期。
两级网表还各自运行 `synth -top spectrum -flatten -lut 4; ltp -noff`。
级数是组合拓扑深度，不是布局布线后的时序。
