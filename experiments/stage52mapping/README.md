# 52m　先登记目标选择和失败

以 `11fcf93` 的工具链和示例为基线。只做显式工程选择。目标包声明单个硬块可接受的 Xumi 运算、两侧宽度或存储字宽和深度、综合选项、实际单元类型和输出引脚。按 Xumi IR、综合前字级 JSON、实际映射三层检查。只接受一对一映射，优化掉、共享、分解和复制等情况保守拒绝。直接门级保留原样，单独核实。

- [UltraPlus](up5k.toml) 使用 [51 的寄存乘法](../stage51timing/Product.xum)，逐项试无符号和补码。用同一 Xumi 分别请求硬乘法与直接门级，映射后各穷举 65,536 对输入。去掉硬乘法选项应拒绝未产生预期硬块的结果。
- [HX1K](hx1k.toml) 使用 [39b 带旁路的单端口对](../stage39b/Manual.xum)和同一套 256 字初值及激励。核对全深度、掩码、碰撞和复位前后观察，禁止块 RAM 时必须失败。
- 另查不支持的目标、位宽、无对应运算、断开硬块输出、修改交付物或目标描述后的复核，失败不能留下冒充成功的输出。原始失败与重建必须可追溯。
- 核实真实功能的实验与命令自身的结构检查分开。布线、时序和模型覆盖另按第 52 阶段各项目核验。

## 复跑

从仓库根执行。需要 Python 3.11+、Yosys 0.52 及其相邻的 yosys-abc、Icarus 12 和已登记的 ice40/cells_sim.v。工具路径和环境见[第 11 阶段](../../docs/stage-11.md#行为验证和重跑)。编译器用基线 `11fcf93` 的默认 Rust release，或用兼容编译器另行比较。

```sh
python3 -m unittest discover -s experiments/stage52mapping -t .
cargo build --release --locked
work=$(mktemp -d)
python3 -m experiments.stage52mapping --compiler target/release/xumi --compare --out "$work/run"
```

每组目录的 `build/` 中保留原始交付物。另有激励、台架与仿真程序。若模型位于其他路径，添加 `--model /path/to/ice40/cells_sim.v`，仍须通过摘要检查。不要复用已存在的输出目录。只跑一项见[使用说明](../../docs/stage-52mapping.md)。

`--compare` 比较[六组归档](results.json)时允许换编译器，仅在 `mapped.json@YOSYS` 一项把安装路径前缀归一为 `@YOSYS@/`。映射工具的 `--check` 对整个交付目录逐文件原样复核，不忽略工具版本、安装路径或实际编译器差异。通过配对检查后仍需单独判断器件容量、时序与仿真模型适用性。
