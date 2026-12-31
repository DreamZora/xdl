# 第 99 阶段　波形指向哪一个实例

**同一份 `frame_mark.xum` 被例化两次。交换两路帧长后，首错仍在第 4 拍沿后，出错实例却从左路换到右路。** 这是[预先登记](../experiments/stage99/wave/README.md)的故障注入。每路按有效采样数打帧，复位取消半帧。把[更新条件](../experiments/stage99/wave/frame_mark.xum#L9)中的 `valid &` 去掉，在离帧尾差一次采样时停顿，就会提前报帧尾。

## 从首错到修复

1. V1 开启 `capture`。首个 `E_MISMATCH` 表明这一拍两路都没有有效输入，短帧路应为 0、实际为 1。诊断主位置指向[顶层输出](../experiments/stage99/wave/Capture.xum#L8)，不是叶模块内的错误条件。由该次构建的 IR 和 netmap 追踪 `mark_a → left.mark → left.pulse`，越过寄存器读沿前的 `left.last`；交换参数后路径对应右路。
2. 核对映射与实际四份文件后看波形。第 4 拍前两路 `position` 都是 2，`valid` 都是 0。只有 `N=3` 时 `last=1`。沿后位置保持，短帧路错误地把 `pulse` 从 0 置为 1。静态追踪给出依赖，实际取值由 VCD 核对。
3. 将 `next pulse = last` 修成 `next pulse = valid & last`。第 4、5 拍停顿时不再打帧，第 6 拍恢复接收时才输出标记。两组均用原输入、原期望完整执行 161 拍。修复前第 9 行第 22 列的 `last` 变成修复后第 28 列的运算符 `&`，驱动引用从一项变成两项。

| 参数 (A, B) | 首错信号 | [调用点](../experiments/stage99/wave/Capture.xum#L6) | 故障版 Verilog / SV 行 | 故障版字级 / 门级 RTLIL 触发器行 |
| --- | --- | --- | --- | --- |
| (3, 5) | `mark_a` | `Capture.left` 第 6 行 | 19 / 17 | 76～85 / 153～158 |
| (5, 3) | `mark_b` | `Capture.right` 第 7 行 | 41 / 37 | 163～172 / 379～384 |

两组故障版和修复版各自检查四个输出。Verilog、SystemVerilog 分别按 2005 和 2012 模式独立解析；两级 RTLIL 先经 Yosys 读入、检查、写出 Verilog。每路均用 Icarus 回放，检查 14 个信号的 321 个沿前或沿后采样点，跳过首次复位沿前。故障版的完整波形按漏判有效输入的模型验证，不能计为满足帧协议。网表检查限于保留原层次和名字的转换，未经过优化或布局。

## 重放条件

故障请求同时保存顶层、叶模块和向量。两份错误包修复前带 `--verify-files` 都可重现，修复后核验当前文件报 `E_STALE`。在另一个空目录用 `xumi --replay-bundle /绝对路径/failure.json` 重放仍得到原始完整诊断，且无文件落地。旧映射配新源码报 `E_STALE_MAP`，新映射配旧输出报 `E_STALE_RTL`。

[验收脚本](../experiments/stage99/wave/__main__.py)在临时副本内注错、修复和重放。运行环境为 Linux、Python 3.14.4、Icarus 12.0、Yosys 0.52。使用相同的 [VCD 采样器](../experiments/stage90debug/wave.py)和时钟节拍。按下列命令核对[原始结果](measurements/stage-99/wave/results.json)，临时 VCD 和包含完整输入的错误包随副本清理。

```sh
source target/p38/env.sh
python3 -m experiments.stage99.wave --compiler target/release/xumi --check
```
