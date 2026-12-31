# 12b 共享测试台对合法名称的兼容性

[12a 的 F21](stage-12a.md) 已在[共享向量回放器](../experiments/syntax/check.py)修复。临时恢复 [FFT 预登记](../experiments/fft/README.md#端口名称修订)中的 `samples`、`bins` 后，1,610 拍和五个源级故障在九条路径上均符合独立预期。仓库里的 FFT 接口和归档保持原样。

## 复现与处理

[最小用例](../experiments/syntax/test_bench_names.py)先单独解析设计，Verilog 用 `-g2001`，SystemVerilog 用 `-g2012`，通过后再加载 SystemVerilog 测试台。复现提交 `8b5cea0018f2` 的 20 个正常组合均在加载测试台时失败，另四个故障组合也止于 Icarus 编译，无法判断电路是否有错。可单独运行其中一例。

```sh
python3 -m unittest experiments.syntax.test_bench_names.BenchNames.test_names
```

修复提交 `363eda46e07e` 保留设计名称，在测试台边界做三项处理。

- 模块名和具名端口连接复用 [sv_id](../experiments/syntax/names.py) 处理 `always`、`input`、`output`、`edge`、`bins` 等词。对照 Rust 输出器还发现 Python 转义表漏掉 `soft`，补齐前两种格式均在具名绑定处失败，现已补齐并验证。测试台内使用 `port$…`、`expected$…`、`before$…`，避免 `samples`、`i`、`dut` 及形如 `expected_q` 的端口覆盖内部对象。
- 生成台使用独立顶层 `xumi$tb`。Xumi 源名称不能包含 `$`，顶层和子模块都可叫 `tb`。复用生成台时，[仲裁串口](../experiments/round_robin/__main__.py)和 [6a](../experiments/stage6a/measure.py) 读取同一个顶层常量。手写测试台的默认入口仍是 `tb`。
- 保留逐位四态比较、首拍复位与沿前和沿后采样顺序。诊断继续报告原端口、实际值、期望值和输入位串。纯输出设计的输入显示为 `inputs=-`，避免空拼接。

故障判据要求 `vvp` 返回 1 且首差与预期匹配。下降沿用例分别改动状态输入和输出表达式，得到 `sample 2: bins=0 expected_bins=1 inputs=010` 和 `sample 2: bins=1 before_bins=0 inputs=010`。另查纯输出设计的首拍错误。Xumi 自身的保留字策略、手写专用测试台与多时钟事件语义不在本次改动范围内。

## 工程复核

提交 `b28448e53ddd` 追加真实工程回归。测试在临时目录只更换端口拼写，同步替换向量和首差判据中的键。复用[独立 FFT 模型](../experiments/fft/__init__.py)和[跨后端执行器](../experiments/baselines/runner.py)。解释器以及 SV、Verilog、字级和门级 RTLIL 各自综合前后，共九路。截断、反向旋转、回绕、有效位提前、缩放错帧分别在第 3、4、5、2、3 拍沿后检出。有效位提前指向 `valid_out`，其余四项指向 `bins`。这些位置是观察点，根因追踪另验。

从仓库根目录执行。完整回归要求 Python、Icarus、vvp 和 Yosys 均在 PATH 中。未指定 `XUMI_COMPILER` 时最小用例改用 Python 原型生成 RTL，九路复核会跳过。此次使用 Python 3.14.4、Icarus 12.0、Yosys 0.52、XDL 0.6.0，冻结二进制 SHA-256 为 `86616c44124b1c0c820d260913182ef73a1aecfe1633dbf60ae38d7e0201af2f`。

```sh
cargo build --release --locked
export XUMI_COMPILER="$PWD/target/release/xumi"
python3 -m unittest discover -s experiments/syntax -t .
python3 -m experiments.fft --compiler "$XUMI_COMPILER" --compare --jobs 2
python3 -m experiments.round_robin --compiler "$XUMI_COMPILER"
python3 -m experiments.stage6a.measure --compiler "$XUMI_COMPILER" --rounds 1 --csv target/bench-smoke.csv
python3 -m experiments.stage5.check_extra --compiler "$XUMI_COMPILER"
python3 -m experiments.stage7d.widths --compiler "$XUMI_COMPILER"
python3 -m experiments.syntax.check_edges --target sv
python3 -m experiments.syntax.check_edges --target v
```

- 语法实验共 118 项通过，无跳过。双格式最小用例也分别用 Python 原型通过。原端口拼写的临时工程和保留现行拼写的 FFT 归档各自通过。
- 仲裁串口两种分频分别回放 4,104 和 10,929 拍，五路一致，两个变异在第 9、6 拍被检出。6a 的四种情景单轮回放通过，只查功能。
- 第五阶段每种 RTL 通过 36 配置、3,746 向量、190 个嵌套运算样本及 38 个打包位宽样本。7d.2c 的 22 配置、1,002 样本在四路通过，64 位进位故障均在第 14 拍检出。手写边沿与锁存测试台的两种格式通过，双沿综合按预期拒绝。
