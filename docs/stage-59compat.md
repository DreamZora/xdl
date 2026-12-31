# 59　两级乘积寄存器的综合兼容性

**相同的两级乘积在纯 Verilog 中也能复现旧版 Yosys 的失败。** [最小电路](../experiments/stage59compat/two.v)只保留无符号 8×8 乘法、一个上升沿时钟和两个依次保存乘积的寄存器。去掉第二级，Yosys 0.52 可以映射。保留两级时，进程以 SIGSEGV 结束，日志停在 ICE40_DSP，没有产生网表。该例不含 Xumi 生成逻辑、使能、复位或目标扩展。

[上游修订 a076ffc](https://github.com/YosysHQ/yosys/commit/a076ffc3f958f2aef2742847ec81e64d95ed3380)记录了匹配输出寄存器时未正确处理缺少 B 输入寄存器的情形，并加入[对应回归](https://github.com/YosysHQ/yosys/blob/a076ffc3f958f2aef2742847ec81e64d95ed3380/tests/arch/ice40/ice40_dsp_outreg.ys)。现象与本例吻合。下文只比较实测的两种构建，未逐版本定位首次修复，也未修改上游或编译器。

## 工程对照

[Product](../examples/stage59/Product.xum)对输入和最后一级输出同步清零，中间两级或三级保留在途乘积。无符号两级取 Verilog、SystemVerilog 和字级 RTLIL。另用字级 RTLIL 跑无符号三级、补码两级与三级。六份输入均用同一默认版 Xumi 导出。普通命令为 `synth_ice40 -device u -top Product -dsp`。在 Yosys 0.52（`fee39a32`）下六次均停在上述步骤。

1. 旧版可在读入后、综合前执行 `select -assert-count 1 w:product` 和 `setattr -set keep 1 w:product`，只对该工程的乘积信号保留边界。六份网表均有一个 SB_MAC16，32 个 SB_DFFSR，以及 32 或 48 个 SB_DFF。该信号名依赖具体工程，禁止在通用编译器或其他工程中自动应用。
2. 在隔离安装的 YoWASP Yosys 0.72（`fef57373c`）上直接综合，六份均完成。两级版仍有 32 个 SB_DFF。三级版将中间流水移入 SB_MAC16，减少 48 个外部 SB_DFF。所有版本仍保留 32 个 SB_DFFSR。两种构建的映射参数也有差异。

这 12 份网表分别由 Icarus 加载固定 iCE40 模型，按[独立计算的历史乘积](../experiments/stage59dsp/replay.py)核对 65,536 对输入、中途同步清零、非采样沿及短脉冲。每份 65,567 拍、196,702 个观察点均符合预期。[逐项归档](../experiments/stage59compat/report.json)单列失败进程、成功网表和完整 DSP 参数。上游版本、构建方式及运行环境同时变化，无法仅由本对照区分其贡献。

**保留数字行为仍须重查时序。** 旧版 keep 产物的参数与目标计时配置有差异，新版三级映射又依赖内部寄存器路径。两条替代方案均未在此进行布局布线或时序签核。需要时序覆盖时使用[已核验的特定配置](stage-59dsp.md)，不能把外置寄存器的时序沿用到内部流水。

## 复测

[离线检查](../experiments/stage59compat/test_archive.py)不调用综合工具。[完整实验](../experiments/stage59compat/__main__.py)需 Linux、上述版本、Icarus、Xumi release 和固定 iCE40 模型。旧版七个已知失败只用于复现检查。完整命令将候选工具装入单独目录，不替换原工具。复测目录须为新路径。比较时编译器变化会提示，其余字段须完全相同。

```sh
python3 -m unittest discover -s experiments/stage59compat -t .
work=$(mktemp -d)
uv venv "$work/alt" --python 3.12
uv pip install --python "$work/alt/bin/python" yowasp-yosys==0.72.0.0.post1310
python3 -m experiments.stage59compat --compiler target/release/xumi \
  --updated "$work/alt/bin/yowasp-yosys" \
  --model "${XUMI_ICE_ROOT:-/usr}/share/yosys/ice40/cells_sim.v" --out "$work/build" --compare
```
