# 四个显式电路的编辑与执行成本

[测量器](measure.py)与[功能验收](runner.py)使用同一组工程源文件、故障和独立向量。先验证功能，再测量相同构建的成本。从仓库根运行，要求 Linux、GNU time、Python 3.10+ 和默认 Rust release 构建。以下以 `fir` 为例，其他工程用 `cordic`、`fixed`、`rle`。短测只检查脚本。

```sh
cargo build --locked --release
python3 -m unittest experiments.baselines.test_measure
python3 -m experiments.baselines.measure fir --compiler target/release/xumi --rounds 2 --cold-rounds 1
python3 -m experiments.baselines.measure fir --compiler target/release/xumi --json target/fir-cost.json
```

## 配对请求

[常驻 V1 接口](../stage7d/README.md)先预热，验证首次构建全部定义。取每个工程首个故障的首差拍与 32 的较大值作为前缀长度，最多取整组向量。每次重放都从复位开始。每轮四步，默认共 101 轮、404 对响应。

| 请求 | 输入与判据 |
| --- | --- |
| `check` | 原样检查全部定义，均应复用，不应发生仿真 |
| `replay` | 复用执行计划，检查每一拍的输入对应的沿前和沿后输出。第一次复位前无定义状态 |
| `fault` | 用首个故障替换工作副本中的唯一源码片段，仍用原有预期。核对成功前缀、首错拍号、沿前或沿后、信号、输入、预期和实际位型。主位置必须与变异版 `netmap` 对应输出的驱动位置一致，次位置为出错向量行 |
| `repair` | 恢复原始源码，重建被改定义及其递归调用者，重绑时序并重建执行计划，结果必须与原始重放一致 |

每步将相同文件和请求另给新目录中的新进程。奇数轮先测新进程，偶数轮先测常驻。计时从文件写完到读取并解析响应，新进程包含启动，外部结果核对、写文件和清理在计时外。冷暖结果只排除 `rebuilt`、`reused`、`timing_rebound` 与 `plan_reused` 四个字段，其余逐项一致。成功响应另验常驻缓存字段。故障响应没有缓存字段。源码改动和错误可观察的位置分别存于 `fault` 与 `schedule.fault.diagnostic`，不能据后者推断根因已自动定位。按轮保存 `times_ns`，逐轮要求同一步骤的快照与响应摘要相同。

## 全量工作与规模

在同一份已恢复的工程中轮转 `sv`、`v`、`rtlil`、`gates` 和 `--sim vectors.jsonl --batch-size 64` 的先后顺序。每项每轮都启动独立进程，默认共 11 轮、55 次调用。四份输出须匹配 `netmap` 摘要，解释器检查全组向量，外部逐项验证首轮结果与后续轮次的摘要。GNU time 包装、进程启动与输出传输计入耗时，外部结果核对不计。记录 `cold` 中的纳秒样本、峰值 RSS（KiB）和输出字节数。新进程测量没有清空系统页缓存。不同电路的测试长度和首错位置不同，不能按本表直接给电路或引擎排名。

P50 取中位数，P95 取升序第 ⌈0.95 × 样本数⌉ 项，默认 101 轮取第 96 项，11 轮取第 11 项。按[规模口径](../../docs/scale-plan.md#怎样计算规模)核对 `counts`。源行数含空行和注释，寄存器、节点、信号按优化前实例路径累计。子实例数与路径字节数不含根。最大扇出只计实例内字级信号引用次数。实际门数和综合后触发器另见功能报告。
