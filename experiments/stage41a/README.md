# 41a　完整分派器时序的事前判据

以 `bd5a2d6` 的 [40b](../stage40b/README.md) 为准。沿用两拍、三拍的 Probe 和四名额 Dispatch，不改接口、复位、队列或首个可见时刻。两种直接 RTLIL 经独立进程综合，用 40a 的 `size` 映射和同组 SG13G2 三角。所有端口按同一上升沿约束，时钟 2 ns，输入 min/max 为 0.1/0.2 ns，输出为 −0.05/0.15 ns，转换时间 0.1 ns，负载 0.05 pF。

1. 在调用 OpenSTA 之前，按真实映射连接从每个数据脚和输出脚回溯全部触发器 Q 及顶层输入。按源寄存器名检查核心、交易编号、缓冲、流控、取消和复位，额外对照核心的独立区间规格与握手端口。约束脚、时钟、全部起终点、两种模式、实际外延时及裕量均要核对。以每一对起终点的最差路径计数，不能只看全局最差路径。
2. 每套映射故意切断 `ready_out` 到 `ready_in`，应准确丢失两个检查并被拒绝。独立检查映射后的逐事件结果。未覆盖、错误功能和有时序违例分开报告。保存每角数据摘要、各组最差端点和最慢路径单元。
3. 41b 先按观测结果选择改动，再登记判据。保持吞吐、延迟、容量和可见行为的候选与原版逐对复查。新增、消失、变差与修复的路径单独记录。改变协议的方案不能算等价替换。

## 从仓库根复测

使用典型、慢、快三角 [SG13G2](../sta_probe/ihp/README.md#复现)、Yosys 0.52、OpenSTA 2.0.17 和 Icarus 12。归档使用 `bd5a2d6` 的默认程序。重新编译时只允许程序摘要变化。脚本在全新目录里生成 12 组映射、36 份逐端点表、12 份反压故障和 12 份映射后功能结果。逐角只读各自的 `view.lib` 与同一网表的副本。

```sh
cargo build --locked --release --bin xumi
python3 -m unittest discover -s experiments/stage41a -t .
python3 -m experiments.stage41a --compiler target/release/xumi --liberty "$XUMI_LIBERTY" --jobs 6 --compare
```

[实测和限制](../../docs/stage-41.md)另列切断的路径、新增违例、消失端点和对照工程。复测队列另验[单步证明](../stage41proof/README.md)和[定点流水](../stage41bind/README.md)。
