# 30a · FIR 综合差异的事前约定

以 `0c6e7f3` 的默认 `target/release/xumi`（SHA-256 前缀 `5315edc0`）、Yosys 0.52 和 Icarus 12.0 为本轮输入。原[五抽头设计](../../examples/dsp/Fir5.xum)和[移植版](../stage26dsp/fir/Fir5.xum)在[阶段 26](../../docs/stage-26-dsp.md)中，SystemVerilog、Verilog-2001、字级和门级的单元差依次为 −4、+11、−4、−6。先复现，保留原数字和偏离处。实验只改临时工程和本目录候选，不改历史结果或标准库。

1. 按 [F27](../../docs/language-feedback.md#f27-综合流程的可比性)分别从同格式同文件名、相同读入与层次检查开始。在干净进程执行 `synth -flatten -noabc`，另复查历史预检与恢复操作的影响。调试导出和等价检查独立运行。按触发器及类型分解，排除层次元数据，检查实际端口。分开比较乘法器库名、符号扩展、取偶与饱和逻辑，检查组合效应。不能只按顶层增减把差额归给某个组件。
2. 仅使用普通参数化 Xumi 试验改写，保持原接口、明确进位、舍入和饱和规则。单体覆盖小宽度、仅一个小数位、生产宽度及超过 64 位的边界。二态采用整数或精确分数独立判据和组合等价，另查未知输入。若省单元却改变已知位或延迟，拒绝替换。四输出通用单元、触发器和逻辑深度分列，不由此推断器件性能。
3. 原版、移植和候选完整重放[独立卷积](../baselines/fir.py)的 795 拍。保留 52 位状态，比较首个复位前以外的沿前、沿后全部输出。四种输出综合前后分别核对，并检查同宽零扩展在第 4 拍累加从 −6,464 变为 59,072。候选不能改变暂停、清空、复位优先级、状态或接口延迟。保留收益不足、局部失败与未证明的边界。

根目录执行，需 Python 3.11+、默认 Rust release、Yosys、Icarus 和 vvp。

```sh
python3 -m experiments.stage30a --compiler target/release/xumi --jobs 4 --json target/fir30.json
python3 -m unittest discover -s experiments/stage30a -t .
```

[实测与处理决定](../../docs/stage-30a.md)及[归档](results.json)保留历史预检、独立综合、四态反例和完整二态检查。乘法器按整数位宽 W 扫描，单小数位单独检查取偶模块。复测后可用 `cmp target/fir30.json experiments/stage30a/results.json` 核对同版本结果。
