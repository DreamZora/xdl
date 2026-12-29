# 开发版静态程序的交付验证

## 测量前登记

只对照[统一构建记录](../build.json)中的两个静态程序。A 和 R 共用 RC2，B 为开发版。沿用[完整交付的工程、命令与判据](../../stage88release/README.md)，保持 R6c、N4b、R8 的全部输出、硬件来源及错误顺序可核对。逐窗复查输入、程序、亲和性和回执。任何行为或身份差异、监测缺失及执行失败立即停止，保留已有记录。历史各组原判保持不变。

1. 在独立工作目录重建双 RTL、两级 RTLIL、两种映射、重排、移动一行的旧表、实体截断和恢复，另验严格解码、双定义与 RAM 反例。对照每份生成物、错误码和完整回复。核对编译器、源码与构建记录。独立峰值按原逻辑 CPU 2、ABR、BRA、RAB 各一次，共 378 个 GNU time 子进程。每个命令及整套交付均不得超过较高基线的 110%。四格式生成 netmap、原图、重排、仅换旧表与完整交付还应比低基线至少降低 20%。
2. 两条路径分别计时和判定环境。四格式每窗 486 个独立进程。双 RTL 每窗先跑原 270 个进程，随后按相同六轮次序再跑四遍。全量核对每次输出长度、摘要和完整回执。交付合计同轮生成与核验原图，不把重排、旧表和截断加进去。
3. 每条路径各按[独立复测](../../stage88repeat/README.md)最多三组完整双窗。只按环境选首个合格的整组，合格后停止，不按性能或方向重选。每窗一次 15 秒预检，逻辑 CPU 10 和 12 依次计时，监测线程对调，私有调度组仅约束本任务。记录全部预检及运行时监测。两窗均须一分钟负载严格低于 8、未见监测工具、预检本核与运行期同核线程占用严格低于 10%、每项每身份的累计调度等待占比严格低于 1%。第一组六轮与包含补充样本的全窗均须满足等待要求。保留所有窗口，不合格的单列共享主机观测。
4. 原六轮为正式判据。三工程共 30 项，沿用原[配对、等效和停止线](../../stage88release/README.md#新测量的停止线)。四格式交付、原图、重排和仅旧追踪表要求加速，生成与截断查回退。双 RTL 交付、map 生成、原图和重排都要求等效。墙钟与 CPU 分算。六个 B/√(AR) 中第 2～5 小值均须严格位于 (0.95, 1.05) 才满足等效范围。各项同版噪声上限 1.10，沿用原中位比、两窗重复 P95 和独立峰值判据。
5. 双 RTL 补充观测另报每窗全部 30 轮的配对比中位数、每身份 P50 和最近秩 P95、低于或等于 0.95 及高于或等于 1.05 的轮数。同版噪声、中位回退与重复 P95 越线也须单列并停止推荐。补充结果不能冲销原六轮、替代低干扰要求或抵消任一未定项。

## 从仓库根运行

使用 [Linux x86-64 原拓扑与核心调度](../../stage88repeat/README.md#从仓库根复测)、Python 3.14、原静态构建工具、GNU time 和[工程镜像工具](../../stage74/README.md)。先在空目录完成[双程序构建](../build.py)。准备步骤只读两棵源码与静态程序，用相对文件名重新生成所有工程输入，随后在 CPU 2 测独立峰值。两次正式计时彼此错开，并避开其他构建、回放和性能测试。

```sh
set -eu
work=target/integration-delivery
python3 -m experiments.integration.build target/integration
taskset -c 2 python3 -m experiments.integration.delivery.prepare target/integration "$work"
python3 -m experiments.integration.delivery "$work" map
python3 -m experiments.integration.delivery "$work" netmap
python3 -m experiments.integration.delivery.review "$work" --save
```

`series/路径/G-I.json.gz` 是第 G 组第 I 窗，含窗口内各进程和监测记录。每个工程的双 RTL 按六轮一个区段，依次保留原六轮和四次补充观测。调度等待分别对原六轮和全部三十轮求各项上界，环境取两者中更高的值。复核新目录时使用对应的 `controls.json.gz` 和 `series`，不要用其他构建或另一次运行的峰值替换。离线复核无需静态程序。

```sh
python3 -m experiments.integration.delivery.review
python3 -m unittest discover -s experiments/integration/delivery -t .
```
