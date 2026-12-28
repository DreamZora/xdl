# 82　事件执行优化的对照合同

预先固定基线 `1f1dea19`，A 和 R 共用同一二进制，B 使用仅改变事件执行的候选。三个身份使用相同的 release 默认特性、工具链、独立源码快照、测量示例与输入。只在示例的阶段边界读取时钟，不给生产源码插桩。重建记录工具版本、选项、源码清单、成本与实际二进制摘要。

- [R8](../stage74systems/) 使用 2,048 和 24,001 个显式事件，短轨迹是同一整机的前缀。另用[修改后的 Capture](../stage82capture/) 2,544 个双钟事件与单域异步复位的 [Pipeline](../../examples/async_hierarchy/) 16,384 个事件。三种预期分别来自独立引脚记录、交易记录和沿前寄存器递推。每个事件检查所有输出及已知性。另对每条轨迹中点和末尾同时注入错误预期，检查首差位置、引脚、预期和实值。
- 预解码后以预留的轨迹空间运行 `event_slots`，保存每个返回值。计时包括采样及完整记录，不含输入解码、建图、计划、初始化、分配外层缓冲区和逐值校验。按相同边界记录墙钟及当前线程 CPU，记录建模成本、整进程时间、调度等待及进程内读取的峰值 RSS。与第 79 阶段的插桩探针分开。
- 遵照[第 78 阶段](../../docs/stage-78perf.md#第-79-阶段首轮方案)的两个窗口、预热、三段预检、监测、每项 12 个三元组及六种次序各两次的约定。每个样本启动新进程。预检或监测失败则整窗只作诊断，不能裁决。每项单列 `B / √(AR)` 的中位数、同版噪声、快慢次数、P50 与 P95（12 次中为最大值）。两窗口主指标墙钟与线程 CPU 均须达到同方向阈值、无功能差异及峰值和尾部风险，才确认该场景的收益。跨场景或版本默认值另行判断。

## 复测

使用项目固定的 Linux x86-64 环境、Python 3.11+、Rust 1.99、Git 完整历史、tar、可读取 CPU 拓扑与进程时钟的 procfs 和 sysfs。从仓库根运行。执行两份源码快照和冒烟后，在无并发构建且负载稳定时另运行采集命令。输出路径必须尚不存在。若复测其他优化，只能改变仿真实现，仍以同一基线为对照。复测单独归档。

```sh
work=$(mktemp -d)
python3 -m experiments.stage82events.build --out "$work/a"
python3 -m experiments.stage82events.build --rev af2c470b --out "$work/b"
python3 -m experiments.stage82events --baseline "$work/a" --candidate "$work/b" --smoke
python3 -m experiments.stage82events --baseline "$work/a" --candidate "$work/b" --out "$work/run"
python3 -m experiments.stage82events.report "$work/run"
```

正式样本的离线检查会重建三份工程和全部预期，无需编译。原始记录用 ns 和 KiB。程序内的 `rss` 为验证完成后的 `VmHWM`，`fork_rss` 来自父进程 `wait4`，不用于内存判断。`kernel` 与 `thread` 是事件内核墙钟和线程 CPU，`wall`、`cpu_ns` 和 `wait` 是整个工具进程的墙钟、CPU 和调度等待。各项 `direction` 仅判断单窗口中位数，最终还需看合并两窗与尾部的 `verdict`。

```sh
python3 -m unittest discover -s experiments/stage82events -t .
python3 -m experiments.stage82events.report | cmp - experiments/stage82events/summary.json
```
