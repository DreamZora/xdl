# 8a　小电路的直出重放与等价检查

## 从仓库根复测

需要 Python 3.10+、Icarus、vvp 与 Yosys。`--quick` 运行默认参数的 Adder、Arbiter、Counter、65 位嵌套运算和三个故障。完整命令保存实际编译器、输入和产物的摘要、每组单元计数及证明结果。

```sh
cargo build --release --locked
python3 -m unittest experiments.stage8a.test_small
python3 -m experiments.stage8a.small --compiler target/release/xumi --quick
python3 -m experiments.stage8a.small --compiler target/release/xumi --json target/stage8a-small.json
```

## 核对哪些结果

[运行器](small.py)用空 `PATH` 启动指定的 Rust 二进制，分别生成 SystemVerilog 参考、字级 `rtlil` 和单比特 `gates`。Python 原型只提供端口、寄存器位数与时钟合同，测试数据取自[共同清单](../syntax/suite.py)。所有证明都使用同一个 Rust 前端，独立向量有助于发现共同错误。

| 检查 | 每种直接输出的范围 | 失败判据 |
| --- | --- | --- |
| 原始结构 | 14 个电路，36 组 `next`。另测 5 组[嵌套运算](../syntax/verilog_probes.py) | Yosys 读回模块、端口、状态位数或允许单元不符。门级还要求每个连接端均为单比特 |
| 独立重放 | 原始与 `synth -noabc` 后各重放 3,746 个共同样本和 190 个嵌套样本 | 只加载当前候选，用 `write_verilog -noattr` 交给 Icarus。按用例核对沿后输出和指定的沿前交付，任何样本错误都失败 |
| 技术映射前 | 36 组同拍等价 | `proc; opt_clean` 后按命名状态点配对，要求 `$equiv` 非空，`equiv_simple` 后 `equiv_status -assert` 不得留下未证明项 |
| 技术映射后 | 10 组组合 SAT，26 组同步复位基例及归纳 | 采用[原有证明规则](../syntax/check_lowering.py)。`proc; opt; techmap; opt_clean` 后用 `equiv_make -make_assert` 产生非空断言。单钟同步高复位从任意初态开始，第 1 拍约束 `rst=1`，证明第 2 拍起相等，归纳长度上限 4 |
| 故障 | 两个仲裁输出接到同一个授权、计数器复位值改为 1、步长改为 2 | 参考不变，仅重新编译错误 Xumi 的直出产物。两次重放须分别命中第 2、1、2 拍预期首错，核对信号、期望值、实际值与输入。每个错误须在映射前留下未证明项，映射后证明也须失败。工具执行错误和超时均不得算作检出 |

证明限于清单内的二态逻辑、相同时钟与状态编码及上述技术映射步骤。嵌套位宽、多钟和整机重放单列，不计入 36 组证明。此处不涉及重定时、器件映射、物理时序或任意 X/Z 输入下的等价性。
