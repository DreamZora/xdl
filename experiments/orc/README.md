# 用 LLVM ORC 逐拍重放硬件图

这是 6b 的独立长仿真实验。Rust 进程内 JIT 的用法和边界见 [7d.3](../../docs/stage-7d3.md)。默认 Rust 工具仍可在没有 Python 或 LLVM 的环境运行。实验使用 Linux x86-64、Python 3.10+ 标准库、共享版 LLVM 和同一安装的 `llvm-config`，实测 LLVM 21.1.8。从仓库根执行以下命令。

```sh
cargo build --release --locked
python3 -m unittest experiments.orc.test_orc
python3 -m experiments.orc --compiler target/release/xumi
```

[校验程序](__main__.py)在独立目录中调用待测二进制的 `--emit ir`。每次只给模型输入，按 [6a 独立向量](../stage6a/oracle.py)比较所有沿前、沿后输出。首拍沿前及纯组合的沿前观测为空。首拍必须复位有状态设计。程序在编译前后校验二进制摘要。清单与预期如下。

| 电路 | W | 样本 | 额外的源码故障与预期首错 |
| --- | --- | ---: | --- |
| Counter | 默认 4、1 | 192 | 默认配置加数改成 0，第 2 拍沿后 value 应为 1，得到 0 |
| Adder | 默认 8、1、2、65 | 162 | W=65 丢弃扩位进位，第 19 次 carry 应为 1，得到 0 |
| Fifo2 | 默认 8、1、17 | 576 | 默认配置禁止队满同拍出入，第 7 拍沿前 ready_in 应为 1，得到 0 |

合计 9 个配置、930 个样本，另查 3 个故障。缺项、编译失败、错过首个差异或更早出现差异均返回非零。三路径计时方法见[测量说明](MEASURE.md)。

## 原理与边界

- [图转换](lower.py)只读 Rust 已检查的单模块 `xumi-ir-v1`。每个特化生成一个 LLVM 函数。只按图中操作生成代码，不按模块名匹配。使用 1～128 位无符号整数，扩位加先零扩展，回绕加不加溢出假设。支持常量、引用、按位与或非、选择、两种加法、切片与取位。
- 组合电路计算一次。寄存器仅支持单域上升沿、高有效同步复位和常量初值。每次 `step` 隐含一个有效沿。先用当前输入和旧寄存器计算全部沿前输出与下一状态，再用新状态重算输出。拒绝多域、锁存、跨域同步器及其他复位方式。6b 的多钟事件仍由 Rust 解释器和双格式 RTL 验证。
- [LLVM-C 接口](lljit.py)从 `llvm-config --link-shared --libfiles` 加载共享库，解析并验证 LLVM IR，用 ORC LLJIT 查找机器码入口。每个信号占两个小端 64 位字，函数只接收一个缓冲区指针。模型独占状态和 JIT，用 `with compile_ir(graph) as model` 管理生命周期。`model.restart()` 要求下一拍重新复位。
- 实验只接受可信编译器的产物。逐拍 Python 调用、字典转换、进程与文本传输都会产生开销。计时只能说明当前实验路径的成本，不能据此决定 Rust 内嵌 ORC 的切换点。
