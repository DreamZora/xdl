# 并发主机上的双核复核

[负载筛选](../stage82delivery/README.md)和[普通用户核心调度](../stage82cores/README.md)原试验已结束。共享主机仍有任务抢占。本项改为固定物理核，预先声明两种环境各只跑一组，比较每个工作量的累计进程 CPU 和墙钟，区分程序自身的工作量和用户等待。原两项历史试验仍按各自规则排除。

1. `shared` 采用普通用户私有调度组和固定亲和性。`partition` 需用户另行授权临时独占 CPU 分区，采集、XDL 和工具均按普通用户运行。每个模式连续两个窗口，分别用 10 和 12 号 CPU 执行，另一个物理核监测。兄弟线程为 26 和 28。正式开始前分别记录三段五秒的全机预检，逐秒监控，记录真实并发工具和两核占用。不同物理核、模式、历史组的数据均不拼接。功能或继承失配直接失败。
2. 同一份预览 A、RC1 B 和重复预览 R，用 [79a](../stage79a/README.md) 完整交付、故障和逐文件检查，顺序不变，每窗口每项 12 个三元组。进程 CPU 用退出时 `wait4` 取得的用户与系统时间之和，不包含被抢占的排队时间。给出调度等待和原始墙钟，不能通过相减构造理想机器耗时。独立 GNU time 峰值另测。
3. 两项指标均用 [82](../stage82delivery/README.md) 的中位数、同版噪声、方向与预先限定的 ±5% 区间。每窗第 3～10 个顺序统计量须严格落入该范围且同版噪声比不超过 1.10。两窗均满足才能确认同一指标的中位数在范围内等效。仍按旧门槛复核 P95 和峰值。只报告当次模式下两项指标的结论，进程 CPU 不能替代墙钟。
4. 另外，低干扰墙钟判定需两个窗口均满足原全机负载上限 8、无并发工具、未丢监测、策略不变、预检计时核和运行期同核线程均低于 10%，并要求每个身份的每项累计调度等待占比低于 1%。达不到时只报告相应并发模式的观测。独占模式还需核对实际分区状态、有效独占 CPU 和结束后的释放记录，不能只凭启动参数。
## 重建和复核

在 Linux x86-64 的对应拓扑下运行。两组 SMT 线程应分别为 10/26 和 12/28，共 32 个在线逻辑 CPU。代码先查拓扑，不能在其他布局上直接沿用这批记录。两份程序及所需环境见[第 79a 阶段](../stage79a/README.md)。执行期间不要再启动本仓库的编译和硬件回归。原始 RSS 来自[独立的核心调度测量](../stage82cores/rss.json)，本次固定核测量仍用相同版本、输入与校验。重测可按以下命令重新取一份，顺序执行。

```sh
set -eu
work=$(mktemp -d)
python3 -m experiments.stage82cores.memory --preview "$old" --candidate "$rc1" --cpu 12 >"$work/rss.json"
python3 -m experiments.stage82cpu --mode shared --preview "$old" --candidate "$rc1" --out "$work/shared"
for i in 1 2; do gzip -n "$work/shared/$i.json"; done
cp "$work/rss.json" "$work/shared/"
python3 -m experiments.stage82cpu.report "$work/shared"
```

根据[Linux 核心调度说明](https://docs.kernel.org/admin-guide/hw-vuln/core-scheduling.html)，采集器新建私有调度组并让其后代继承。对每次实际计时的子进程，在停止墙钟后、回收前检查组身份和亲和性。CPU 10、12 分别做计时与监测，下一窗互换。计时边界不含检查本身。未改系统的绑核设置，不能消除抢占、共享缓存、频率和 I/O 波动。

另设的 `partition` 入口只供已获授权、由系统提供[独占分区](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpuset)的普通用户使用。程序不会请求提权、分配 CPU、迁移其他任务或修改系统配置。若实际调度域和独占 CPU 不符则拒绝，报告还需分区管理方在撤销后提供 `release.json` 中的 `removed`、`before`、`after` 和 `elapsed` 字段，对照撤销状态、两次主机 CPU 集及持续秒数。共享主机的证据不可充作独占运行。

离线核对通过[两个窗口的 720 份命令及采样](shared/summary.json)重算统计。详见[结果与限制](../../docs/stage-82delivery.md)。

```sh
python3 -m unittest experiments.stage82cpu.test_fixed experiments.stage82cores.test_cores
python3 -m experiments.stage82cpu.report | cmp - experiments/stage82cpu/shared/summary.json
```
