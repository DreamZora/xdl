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

## 环境复查的停止条件

首组第一窗口的预检已经同时发现主机负载和物理核占用超限。在查看分段或汇总性能结果前固定以下条件。

1. 最多四组，每组均为一对完整的窗口。每个窗口的预热、预检、顺序、时钟策略、排除原因和完整测量都保留。先等协调好的安静时段，不能因预检发生在不同时间而合并两个组的窗口。
2. 只按环境决定是否复测。第一组两个窗口都满足预检、运行监测和相同调频策略时立即停止。否则经协调可在新目录重做整组。任何功能、输入或首错不一致直接停止调查，不能继续筛选。不得看耗时、快慢次数、同版噪声或场景是否达标来决定补测。
3. 先用 `python3 -m experiments.stage82events.screen 目录` 查看环境。归档每个启动的组，包括所有无效窗口。若有整组满足环境条件，则只按该组既定判据裁决。达到上限也没有整组合格，或不能再取得独立窗口，则仅保留诊断，不宣称提速。

首组原始数据和各项统计在当前目录。后续独立组按顺序放在 `group2/`、`group3/` 和 `group4/`，仅为实际执行的组建目录。各组均保留 `1.json.gz`、`2.json.gz`、`environment.json` 和 `summary.json`。前两份是原始归档，后两份分别用 `screen` 和 `report` 重建。全部执行结束后运行下列命令，核对输入、程序、调频策略、资格与停止条件。若 `selected` 为空，则没有可用于性能裁决的完整组。

```sh
python3 -m experiments.stage82events.series
```

为协调并行任务，第二组起每组另做启动前的空闲检查。三段五秒内一分钟负载始终小于 5.5、没有并行工具且有空闲物理核才启动，记录在 `ready.json`。这是为了找到可能合格的时段，不代替每个正式窗口自己的预检和监测。启动条件连续三分钟没有满足则退出等待协调。复测时先按上面的命令生成首组 `$work/run`，再运行以下命令，在同一目录下保留各整组。重复执行会先检查已有组。

```sh
python3 -m experiments.stage82events.resume --baseline "$work/a" --candidate "$work/b" --out "$work"
```

本次归档的第四组启动前，另由外部调度方筛选过一次主机负载低于 3、可用核最差占用低于 4% 的时段。原始记录为 [quiet.json](group4/quiet.json)。该记录只用于解释本次调度时机。复核脚本检查该记录和原先的启动检查，正式判据与前三组相同。重做这个额外的调度检查可先运行下列命令，观察负载与最小占用，再在空闲时启动上述 `resume`。

```sh
python3 -m experiments.stage78perf --out "$work/quiet-check.json"
python3 - "$work/quiet-check.json" > "$work/quiet.json" <<'CHECK'
import json, sys
with open(sys.argv[1]) as raw:
    data = json.load(raw)
env, choice = data["environment"], data["decision"]
peak = max(s["load1"] for w in env["windows"] for s in w["samples"])
if choice["reasons"] or peak >= 3 or choice["worst_busy"] >= .04:
    sys.exit("wait for an idle interval")
print(json.dumps(env, sort_keys=True))
CHECK
```
