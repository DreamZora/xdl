# 不拆总线，直接检查高位

从仓库根用一个启用 ORC 的 `xumi` 读 [512 位组合电路](lane.xum)和[两个输入](sample.jsonl)。第一组把两个最高位相加，第二组在全一的字上加一。`total` 均应为 2^512；`signed_total` 分别为 2^512（−2^512 的 513 位编码）和 0。

```sh
d=experiments/stage143compute
x=target/static-orc/x86_64-unknown-linux-gnu/release/xumi
"$x" "$d/lane.xum" --sim "$d/sample.jsonl" --engine orc
"$x" "$d/lane.xum" --events "$d/sample.jsonl" --engine orc
```

## 独立复核

宿主用 Linux、Python 3.10+、bubblewrap、ldd 和 readelf。隔离区只挂载指定的可信程序、该程序需要的运行库和临时工程。静态程序不需要运行库。硬件检查另需 Yosys、Icarus 和 vvp；为百万门的[全积](product.md)保留足够的临时空间。

```sh
python3 -m experiments.stage143compute "$x" --jit
python3 -m experiments.stage143compute.distance "$x"
python3 -m experiments.stage143compute "$x" --hardware
```

- 不带选项只检查解释器。加 `--jit` 还要求 ORC 全部通过；若要复现旧问题，改用第 142 阶段的 ORC 程序和 `--baseline`，要求两个 ORC 模式均实际返回原位宽诊断。
- 主机先生成[独立整数预期](arithmetic.py)。两类引擎分别按隐式采样和显式事件检查 V1 请求，按行核对结果、首错、错误前缀和计划复用。每个成功的配置打印一条 JSON。
- [移距越界](distance.py)另将距离端口拓宽至数据字宽，显式要求两个引擎都检查移距的最高位，不能只取低位。
- `--hardware` 可和 `--jit` 同用。它会读取实际导出的 Verilog、SystemVerilog、字级 RTLIL 和门级 RTLIL；各档综合范围见[验收报告](../../docs/stage-143-compute.md)。原始预登记见[判据](plan.md)。
