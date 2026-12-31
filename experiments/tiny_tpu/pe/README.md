# N1b.2 · 单个处理单元和两种相邻连接

[Pe](../../../examples/tiny_tpu/Pe.xum) 复用 [Mul8](../../../examples/mac/Mul8.xum) 的定宽乘法。[PeRow](../../../examples/tiny_tpu/PeRow.xum) 将激活值向右传一级。[PeColumn](../../../examples/tiny_tpu/PeColumn.xum) 将部分和向下传一级。各自核对所有寄存器输出，详见[验收结果](../../../docs/stage-n1b2.md)。

## 从仓库根复测

Rust release 和 Python 3.10+ 即可完成单元测试及 24 个事件的单 PE 短测。所有数在端口上均按补码位型读写。`--events` 每行带完整输入和事件稳定后的预期。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/tiny_tpu -t .
target/release/xumi examples/tiny_tpu/Pe.xum --lib examples/mac/Mul8.xum \
  --events examples/tiny_tpu/short.jsonl
```

以下需要 Icarus Verilog、vvp 和 Yosys。`--local` 只运行 Xumi 和四种输出，不能据此签收上游对照。`--quick` 只取每组 24 个定向事件，仍检查六个变异。去掉该选项后每个顶层增加 512 轮固定种子激励及低电平期间的异步复位。

```sh
python3 -m experiments.tiny_tpu.pe --compiler target/release/xumi --local --quick
```

## 完整对照

采用 [N0](../README.md#重放) 的 tinycomputers/tiny-tpu 修订 `910063ac2019e1ac8646d64ad176afd2c22a5d91`。[上游 PE](https://github.com/tinycomputers/tiny-tpu/blob/910063ac2019e1ac8646d64ad176afd2c22a5d91/rtl/pe.sv) 和[阵列接线](https://github.com/tinycomputers/tiny-tpu/blob/910063ac2019e1ac8646d64ad176afd2c22a5d91/rtl/systolic_array.sv) 采用 [MIT 许可](../../../examples/tiny_tpu/LICENSE.tiny-tpu)。准备固定版本的本地 Git 仓库，设置 `TINY_TPU` 指向它。完整对照另需 Git、GNU Make、C++ 工具链和 Verilator。此处的上游 PE 对照直接使用 SystemVerilog 测试台，无需 cocotb。

```sh
python3 -m experiments.tiny_tpu.pe --compiler target/release/xumi \
  --upstream "$TINY_TPU" --json target/n1b2.json
```

在 Linux x86-64 上另有 LLVM 21 和 `llvm-config` 时，增加引擎边界测试。正式记录包含此项。仅复测上游时可单独调用 `upstream`，切换 Verilator 版本时核对测试台、输入与输出摘要。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/n1b2/orc
python3 -m experiments.tiny_tpu.pe --compiler target/release/xumi \
  --upstream "$TINY_TPU" --orc target/n1b2/orc/release/xumi --json target/n1b2.json
python3 -m experiments.tiny_tpu.pe.upstream --upstream "$TINY_TPU" \
  --json target/n1b2-upstream.json
python3 -m experiments.tiny_tpu.pe.edits --compiler target/release/xumi \
  --json target/n1b2-edits.json
```

[连续编辑](EDITS.md)在 Linux 单独测量，默认 101 轮。`--rounds 2` 只验证脚本。N0 整阵列参考重放和 N1a 的同步算术回归分别见 [N0](../README.md) 和 [N1a](../../mac/README.md)。

## 判据

- [整数模型](oracle.py)只在上升沿读取旧权重，使用 Python 整数做乘加，结果按 32 位取模。首行在低时钟下断言复位。检查连续装载、保持、两个方向的溢出、运行中无沿脉冲、复位与有效沿同到及重启。行切片使用互斥列选，列切片共用选择信号。列选择发生器和完整调度属于 N2。
- [上游](upstream.py)读取固定提交中的源文件。只编译原始 `pe.sv` 和独立测试台。对单个实例、横向两个实例、纵向两个实例分别核对每次输入回显和全部输出。没有修改上游实现。上游与 Xumi 的原始轨迹编码不同，逐项比对同一独立数值预期。
- [Xumi 入口](./__main__.py)用空 `PATH` 调用指定二进制，检查事件数、逐行结果、引擎、首错输入与已完成前缀。`netmap` 核对源文件、产物摘要、实例路径、邻接引用及三处更新的 Xumi 源行。[硬件重放](hardware.py)分别解析两种 RTL，读回字级和门级 RTLIL，检查层次、每条连接、状态位、复位极性与单元种类。每种产物在 `synth -noabc` 前后分别运行 Icarus，未知输出、截断、漏行和额外输出均不通过。
- 故障在临时副本中逐个修改 Xumi，保留原输入和预期。六个变异都需要编译成功。解释器应精确停止在第一处错误，硬件路径须收完整轨迹并定位相同首差。跨版本采集时保留编译器、工具和测试配置，单元数量仅在相同流程中解释。
