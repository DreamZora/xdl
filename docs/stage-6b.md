# 6b · 逐事件仿真与复位

## 先固定观察点

[手写事件表](../experiments/stage6b/cases.py)以输入列和输出列定义每个观察点，独立于 Rust、Python 前端和生成的 RTL。前七个设计来自[时钟样例](clocking.md)，共 132 次观察。另用两份直接异步复位设计和一份调换域及块顺序的 LevelBridge，合计 10 组、210 个事件。每个实现都应独立通过整份清单。

| 设计 | 要抓住的首个偏差 |
| --- | --- |
| rising、falling、both | 初始低电平不触发下降沿。使能关闭时复位仍在指定沿生效。把 rising 的 `enable ? d : sample` 改为 `enable ? !d : sample`，第 5 个事件须报 `q` 预期 1、实值 0 |
| high、low | 首次关闭为未知，打开后即使门信号不变也要随数据更新，关闭后保持 |
| phases | 首行时钟已高，两路都未知。首个下降沿只初始化下降沿的状态 |
| level 和反序版 | 停钟断言、释放被打断、两域同时取样、目的沿间短脉冲漏采。两份源码每个观察点都要一致 |
| async_high、async_low | 高有效置 1 和低有效清 0，停钟也立即生效。解除后第一个有效沿即可采样 |

[LevelBridge 重放文件](../examples/clocks/level.jsonl)中，第 2 个事件目的时钟未动，`seen_out` 已经清零。第 8、10 个事件用于释放，第 12 个事件首次采到 1，第 14 个才可在输出见到 1。第 17 个事件两钟同时触发，源从 1 变 0，目的第一级仍取到 1。因此第 19 个事件仍输出 1，第 21 个才输出 0。第 43 个事件在释放途中重新断言，必须重新计满两沿。

## 验收命令与失败条件

在仓库根运行。独立轨迹自检只需 Python 3.10+。全流程要求本次构建的 Rust 二进制、Icarus Verilog 和 Yosys。

```sh
python3 -m unittest experiments.stage6b.test_cases
cargo build --release --locked
target/release/xdl examples/clocks/level.xdl --events examples/clocks/level.jsonl
python3 -m experiments.stage6b --compiler target/release/xdl --json /tmp/xdl-6b.json
```

解释器和两种 RTL 都要逐事件核对每个输出，未知也要精确匹配。两种 RTL 先按各自语言模式单独解析，再带测试台运行。双沿同写默认导出必须报 `E_TARGET`，仅显式 `--sim-rtl` 后验证行为，排除在综合清单外。把目的域输出直接接到源域的 `held` 时，诊断须包含 `E_CDC`、`src` 和 `dst`。缺项、故障未被发现或工具失败均不能判为通过。
