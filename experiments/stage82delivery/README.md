# 82　重新测量完整交付

沿用 [79a](../stage79a/README.md) 的两份静态程序、全部输出及首错检查。独立于历史样本，只使用新的整组记录。所有候选都不改变解析或校验强度。历史第 79d 阶段缺少第二个有效窗口。

1. 先停止本项目与测量无关的构建。一次最多四组双窗口，连续运行，第一组两个窗口均通过原环境检查就停止。每个窗口重新做三次五秒预检。整组失败时完整保留，不能从不同组抽取两个窗口。复测停止只看环境条件，不看程序速度或相对方向。
2. 交错顺序、同版对照、工作量、干扰判定和版本判据见[78](../../docs/stage-78perf.md)。若两个窗口的耗时变化落在噪声内，报告变化区间和未达到的阈值，不能据此宣称等速。另以事前限定的 ±5% 实用等效范围对每轮配对比做非参数中位数区间检验。12 组取第 3 和第 10 顺序统计量，双侧覆盖率 96.14%。两个窗口的两个界限都严格位于范围内且同版噪声不超 10%，才可对该工程的交付中位延迟给出此范围内等效的结论。另核对相对两份基线的 P95、内存和正确性。
3. 峰值另用小进程 GNU time 启动，避免 Python 调用方影响，复核完整输出与首次故障。不得使用未隔离的 RSS 上界确认峰值。发布候选冻结不改。
## 从仓库根复核

工具和两份历史程序的重建见 [79a](../stage79a/README.md)。需要支持 `pidfd_open`、`wait4` 及 CPU 拓扑和同核占用采样的 Linux x86-64，另装 GNU time。两次独立采集不要并发运行。选择空工作目录。若上一次预检没有满足安静条件，使用相同目录重启，已开始的窗口不得删除或替换。

```sh
work=$(mktemp -d)
python3 -m experiments.stage82delivery.memory --preview "$old" --candidate "$rc1" >"$work/rss.json"
python3 -m experiments.stage82delivery --preview "$old" --candidate "$rc1" --out "$work"
python3 -m experiments.stage82delivery.report "$work/evidence" --pack "$work"
```

第一组直接按第 79a 阶段执行，两个窗口均未进入计时。从第二组起为减少无效采样，在原先两次预检外另等一次启动条件。取到一分钟负载低于可用 CPU 数的 3/16、无并发工具及不可读进程的时刻，再查三段五秒。要求原环境检查通过且最佳物理核两个逻辑线程的最高占用小于 5%。等待五分钟仍不满足则返回，之后可续跑。这不改变预先指定的计时条件、排除规则和停止条件。

独立峰值在 A、B、R 三种位置轮换，逐次删除旧产物再生成。每个阶段独立启动 GNU time，核对所有交付文件与验证回执的 SHA-256。另跑三项对照，映射的无意义空白应通过，陈旧映射和截短 RTL 均须报告预期首错。结果取每个身份三个轮次全部阶段的最大值。另见[复测报告](../../docs/stage-82delivery.md)。

```sh
python3 -m unittest discover -s experiments/stage82delivery -t .
python3 -m experiments.stage82delivery.report | cmp - experiments/stage82delivery/summary.json
```
