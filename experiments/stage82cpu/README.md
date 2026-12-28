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

使用 [Linux 独占分区](https://docs.kernel.org/admin-guide/cgroup-v2.html#cpuset)的验收见下节，不能复用共享主机的两次测量。

离线核对通过[两个窗口的 720 份命令及采样](shared/summary.json)重算统计。详见[结果与限制](../../docs/stage-82delivery.md)。

```sh
python3 -m unittest experiments.stage82cpu.test_fixed experiments.stage82cores.test_cores
python3 -m experiments.stage82cpu.report | cmp - experiments/stage82cpu/shared/summary.json
```

## 独占分区的独立记录

[独占结果](partition/summary.json)使用单独的两个窗口和[独立峰值](partition/rss.json)。本次调度分区由本机管理员临时提供，限定为 `10,12,26,28`。程序只在普通用户身份下执行，核对每个已停止计时且尚未回收的子进程仍与采集器属于同一分区。调度组、CPU 和亲和性检查沿用共享模式。两个窗口结束后在同一分区另测 GNU time 峰值。

在已获授权、受限于上述四个逻辑 CPU 的会话中执行以下命令，输出目录需尚不存在。分区管理方负责计时、限时撤销和独立核对恢复后的 CPU 集。本仓库的测试不设置特权，也不为测试修改其他进程。

```sh
set -eu
python3 -m experiments.stage82cpu --mode partition --preview "$old" --candidate "$rc1" --out "$work/partition"
python3 -m experiments.stage82cores.memory --preview "$old" --candidate "$rc1" --cpu 12 >"$work/partition/rss.json"
```

分区撤销后，由管理方将真实[释放回执](partition/release.json)放入本次的 `$work/partition/release.json`。每次单独记录，不能沿用本仓库的回执。回执中的 `before`、`after` 为宿主机根 cgroup 在分区建立前及撤销后的有效 CPU 集，`cpus` 为临时分区 CPU，`elapsed` 为分区存续秒数。要求分区已删除、程序正常退出，存续时间覆盖两窗的预检和采样且不超过 600 秒。

```sh
for i in 1 2; do gzip -n "$work/partition/$i.json"; done
python3 -m experiments.stage82cpu.report "$work/partition"
```

离线测试不会创建分区或启动权限弹窗。真实记录复算与内存中的缺项、错误成员关系、撤销失败和超限反例分开。

```sh
python3 -m unittest discover -s experiments/stage82cpu -t .
python3 -m experiments.stage82cpu.report experiments/stage82cpu/partition | cmp - experiments/stage82cpu/partition/summary.json
```
