# N1b.2 · 两个 PE 共用同一定义时怎样复测编辑

[PeRow](../../../examples/tiny_tpu/PeRow.xum) 把左侧激活值传到右侧，两颗 [Pe](../../../examples/tiny_tpu/Pe.xum) 各自接收部分和，内部使用同一份 [Mul8](../../../examples/mac/Mul8.xum) 定义。利用这两层调用关系，分别改变右侧实例的一处输入接线和共享 PE 的一条更新式，检查哪些定义失效。改动只在临时目录生效，用于检验缓存与诊断。

## 从仓库根复测

需要 Linux 和 Python 3.10+。执行以下命令可运行单测、两轮冒烟和默认的 101 轮配对测量。

```sh
cargo build --release --locked
python3 -m unittest experiments.tiny_tpu.pe.test_edits
python3 -m experiments.tiny_tpu.pe.edits --compiler target/release/xumi --rounds 2
python3 -m experiments.tiny_tpu.pe.edits --compiler target/release/xumi --json target/n1b2-edits.json
```

## 每轮九步

[脚本](edits.py)先启动一个常驻 V1 进程，首次用原始文件重放 24 个事件作为预热，检查三个定义都已构建。每轮恢复到同一套初始文件。每次成功重放都核对三个寄存器在两个实例中的可观察值、事件顺序、检查数和实际引擎。输入预期来自[独立整数模型](oracle.py)。测试偏置按 32 位回绕，只在解除复位并采样后生效。沿间复位及释放时保持清零。

| 请求 | 改动 | 常驻会话应有的结果 |
| --- | --- | --- |
| `check` | 仅检查原始工程 | 复用 PeRow、Pe、Mul8，不运行仿真 |
| `replay` | 从复位重新开始 | 命中执行计划，全部事件通过 |
| `right` | 右侧实例的部分和输入加 1，同步更新预期 | 只重建 PeRow，左侧结果不变 |
| `stale` | 换回旧预期，保留右侧偏置 | 前 3 个事件相同，第 4 个事件报 `E_MISMATCH`。定位到 `right.psum_out` 和向量第 4 行，`psum_out1` 期望 33、实际 34 |
| `update_vectors` | 仅修正预期 | 复用全部定义和执行计划 |
| `shared` | 在上一步基础上给 Pe 的部分和更新再加 1 | 重建 Pe 和 PeRow，复用 Mul8。相对基线，左侧加 1、右侧加 2 |
| `bad_reset` | 单独把 Pe 改为同步复位 | `E_RESET` 指向 `PeRow.left` 的复位实参和 Pe 的域声明，不执行重放 |
| `repair` | 恢复 Pe 的直接异步复位 | 复用最近成功的定义和计划，左右偏置仍生效 |
| `restore` | 去掉两处偏置并恢复原始向量 | 重建 Pe 和 PeRow，复用 Mul8，重新核对原始结果 |

## 计时口径

每一步另起一个新进程，使用全新临时目录中的相同文件。奇数轮先测新进程，偶数轮先测常驻进程。两侧都从保存之后计到解析完整响应，新进程包含启动。文件写入、进程清理和外部结果核对不计时。两项预期失败单独计时，按失败时实际取得的诊断和轨迹前缀核对。

冷热响应除构建和计划复用字段外应逐项一致，各轮同名步骤的响应摘要也必须相同。常驻进程另核对重建、复用、时序重绑定与计划命中。输出每步两组 P50 和 P95，单位为纳秒。JSON 的 `times_ns` 保存逐轮样本，`schedule` 保存输入与响应摘要、缓存结果或首错详情。此处的时间包含请求传输和预期检查，仅反映这份两级工程的交互成本。
