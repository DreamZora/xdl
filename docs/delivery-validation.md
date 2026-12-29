# 开发版交付验证

## 程序、输入和首错

用[统一构建](../experiments/integration/production.json)的两份真实静态程序，A 与 R 共用原 RC2 `d3f70c13`，B 来自开发版修订 `61333101`，SHA-256 以 `3aaec237` 开头。比较完整程序，无法从两者的时间差单独估计某一处改动。[测量前登记](../experiments/integration/delivery/README.md#测量前登记) `567875d0`。

[实际功能记录](../experiments/integration/delivery/production/controls.json.gz)重新执行 R6c pipe/race、N4b irq、R8 handoff。三工程两种 RTL、两级 RTLIL 以及 map 和 netmap 共 18 对交付件，长度和 SHA-256 均与历史输入一致。在每份源码前加一个空行生成旧图，恢复源码后把旧表换入当前图。完整旧图报 `sources`，只换旧表报 `definitions`，同一份错表再遇截断门级文件仍先报表错。原图遇截断实体则报末行缺少换行符。每程序共 57 次系统核验，其中 18 次通过、39 次预期拒绝。两程序回复、严格解码、重复键、深度、两定义和 RAM 注释控制均经原始记录复核。

[历史构建](../experiments/integration/build.json) `9ffbb5b2` 也完成了功能与独立峰值测量，随后因混合重放需要调整发行配置，未开始正式交付计时。原[功能与峰值](../experiments/integration/delivery/results/)保留。按[重新登记](../experiments/integration/delivery/README.md#构建更换与历史记录) `5e8eeb1b` 重新测量 `3aaec237`，以下均使用新一轮的原始样本。

## 独立进程峰值

[原始记录](../experiments/integration/delivery/production/series/rss.json.gz)与[离线表](../experiments/integration/delivery/production/series/peaks.json.gz)来自逻辑 CPU 2 上的 378 个独立 GNU time 子进程。ABR、BRA、RAB 三轮各一次，取各身份的最高 KiB。交付取同一身份的全部正常交付命令中最高值。表中原版用 A、R 中较低的峰值。

| 工程 | netmap 生成原版 | 开发版 | 降幅 | 四格式交付原版 | 开发版 | 降幅 | 双 RTL 原版 | 开发版 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| R6c | 253,780 | 81,544 | 67.87% | 430,768 | 107,064 | 75.15% | 24,792 | 24,524 |
| N4b | 770,672 | 215,860 | 71.99% | 1,352,908 | 315,704 | 76.66% | 42,024 | 41,752 |
| R8 | 292,220 | 95,972 | 67.16% | 495,116 | 126,264 | 74.50% | 33,688 | 33,680 |

三工程的四格式交付峰值都出现在核验。生成 netmap、原图、重排、只换旧表和整套交付均满足降低 20% 的要求。双 RTL 交付及其余单项均未超过较高基线的 110%。峰值与计时使用独立进程，不采用 Python 启动器的 `wait4` 内存上界。
