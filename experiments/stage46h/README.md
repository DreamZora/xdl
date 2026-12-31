# 46h 全积组件验收约定

使用 43 阶段默认及 ORC 构建，固定公开逻辑导入 `std.product`。不依赖候选运算符、编译器按名处理、目标原语或运行时生成 Xumi。只比较已知二态输入，乘数为正宽度 A、B，B 的展开上限为 65。全积无新增状态、延迟或溢出端口，返回 A+B 位。对补码输入保留结果的完整补码位串。

- 穷举 1～5 位所有有序宽度组合的所有输入。增加 8、17、32、64、65 位零、极值、最高位、交错及异宽向量。Python 任意精度独立求值，核对每一位。解释执行和显式 ORC 分开计数，超界必须给出诊断，拒绝和回退不计通过。
- 两个实际调用点保留原版 Mul8，另建以逻辑导入替换的同形版本。Mac1 核对沿前权值、同拍加载、负数扩展和累加回绕。Fir5 核对常系数、历史抽头、停顿、清空、舍入与饱和。保持位宽、沿和状态位。原计划外另加无符号调用时单列。
- SV、Verilog、字级 RTLIL 和门级 RTLIL 各核对原始与综合后输出。记录同一通用综合流程下的逻辑单元、组合深度和状态位，按格式报告差异。区分综合前固定展开与综合后常量消除。结果不代表 FPGA 映射、专用乘法单元推断、布线时序或不定态语义。
- 保留参数越界、私有成员访问、运行时直接相乘及可编译错算的反例。核对错算首次拍号、端口、预期与实际值。若资源、执行或宽度受限，保留能复现的失败边界。

## 补充器件对照

四格式矩阵启动后，另设 8×8 双变量输入单输出探针。固定 Yosys `synth_ice40 -device u -dsp`，比较标准库两种全积、原手写 Mul8 与同宽 Verilog 显式乘号，对乘号另关掉 DSP 重测。核对映射前 `$mul`、映射后每种单元、无寄存和独立 Python 预期。每种映射用同工具版本的 `cells_sim.v` 穷举 65,536 对输入，比较完整 16 位。该对照不作器件映射承诺，不推断物理频率。

## 补充未知位对照

已知输入验收与器件对照之后，取 3×3 穷举每个输入位为 0、1、X 的 729 组。四格式原始和通用综合后通过 Icarus 逐位读取。对每组穷举所有二态补全，仅在所有具体乘积的某位一致时将该位视为可知。若网表输出确定值与某个具体补全相反即报错，若输出 X 且所有补全一致则记为少保留一位。统计综合前后变化并保存首例。这是保守性审计，不能据此规定 Xumi 的四态乘法。

## 从仓库根复测

历史验收从 Git 修订 `e003526f` 读取原始电路、乘法库、测试台和四份对照报告。验证现行示例用 `xumi project examples/stage46h/xdl.toml --matrix`。

使用 Python 3.11+、Icarus 12.0、Yosys 0.52 和同一安装下的 `share/yosys/ice40/cells_sim.v`。设备模型也可用 `--model` 指定。两份编译器采用[阶段 43](../../docs/stage-43.md#从完整历史复跑)的默认构建和启用 `llvm-orc` 的构建。在单独签出的 `abea642` 构建二者，然后回到此版本的仓库根运行下列命令。用已有构建时直接提供绝对路径。

```sh
exe=/absolute/path/default/release/xumi
jit=/absolute/path/jit/release/xumi
python3 -m unittest discover -s experiments/stage46h -t .
python3 -m experiments.stage46h --compiler "$exe" --orc "$jit" --quick
python3 -m experiments.stage46h.sweep --compiler "$exe" --orc "$jit" --compare
python3 -m experiments.stage46h.ternary --compiler "$exe" --compare
python3 -m experiments.stage46h.device --compiler "$exe" --compare
python3 -m experiments.stage46h --compiler "$exe" --orc "$jit" --jobs 3 --compare
```

`--quick` 仍查所有源、网表映射、参数、故障和软件轨迹，跳过外部硬件回放。省略 `--orc` 时不测 JIT。四种报告的 `--compare` 都严格核对工具或程序摘要，换编译器时改用 `--json target/新文件.json` 另存后复核。目标文件必须不存在。完整矩阵使用 `synth -flatten -noabc`，65×65 的大组合网表回放最慢。设备对照另走 `synth_ice40`。

原版 `Mac2` 保留原顶层，只替换子模块 `Mac1`。将上文的 `exe` 设为绝对路径，再在临时目录中查看历史输出：

```sh
work=$(mktemp -d)
git archive e003526f examples/stage46h examples/mac stdlib/std | tar -x -C "$work"
cd "$work"
"$exe" examples/stage46h/Products.xdl --library std.product=stdlib/std/product.xdl -P A=17 -P B=8 --emit sv
"$exe" examples/mac/Mac2.xdl --lib examples/stage46h/Mac1.xdl --library std.product=stdlib/std/product.xdl --emit v
"$exe" examples/stage46h/Fir5.xdl --library std.product=stdlib/std/product.xdl --emit rtlil
```
