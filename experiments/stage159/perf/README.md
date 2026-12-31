# 反复审阅同一工程要等多久

在[第 156 阶段](../../../docs/measurements/ai-edits/README.md)的两个小工程和 98 个计数器的控制工程上，分别用同一程序的单次命令和常驻请求审阅内存草稿。基线 `4a0af7b5` 只支持单次命令。先从仓库根核对原有检查，Python 3.10+ 只负责宿主准备工作副本和计分：

```sh
python3 -B -m experiments.stage159.perf.cases "$BASE"
```

| 工程 | 正常编辑 | 另行改坏后首差（沿后） | 状态位 | 编辑所选测试 / 恢复时全量 |
| --- | --- | --- | ---: | ---: |
| 压机 | [只增加右路采样级](../../stage156hold/answers/press/review/3/) | 检测改用右路使能。第 3 拍 yd 应为 4、实际 2 | 17 | 2/2 |
| 转发器 | [同时更改编码与解码](../../stage156hold/answers/hub/review/1/) | 只改发送端。第 2 拍 left 应为 2、实际 1 | 14 | 2/3 |
| 控制 | [共享计数器](../../stage153/control/bucket.xum)从减法修复为加法 | 每次加多 1。第 5 拍 value 应为 9、实际 10 | 393 | 1/4 |

[输入与判据](cases.py)在三组工作副本分别取快照、提交两种等价编辑、提交错稿、重新提交正确稿并全量检查，最后撤回草稿，要求回到相同原版上下文。两个小题的六拍输入对照[接收历史模型](../../stage156hold/oracle.py)，包含接线与状态预算；控制的四项输入按[独立模型](../../stage153/control/oracle.py)依次用种子 153～156 各取前 260 拍。所有工作负载都限制展示 64 个信号，不限制已选测试的比较范围。

## 计时前约定

- 对同一优化构建制作三份独立文件。A、R 用单次 CLI，B 用 V1。每窗固定一个核，按六种排列轮换每组调用的次序。全部命令用默认解释器。
- 建立基线、连续改稿、报错、全量恢复、撤回各 12 轮会话；持续热编辑另测 101 轮，逐轮交替两份表达式不同但行为一致的正确稿。每份报告与同一工作副本的单次命令核对测试、首差、接线、状态、硬件差异及上下文，失败不得省略。
- 单次 CLI 计启动到收齐输出并退出；V1 单列进程启动、发首条请求至收齐、后续热请求。预备文件与请求编码、宿主判读不计时。峰值另列，避免把 Python 启动器内存算进 CLI。
- 报告 P50、P95（升序第 ⌈0.95n⌉ 项）。逐轮用 B / √(A×R) 取中位比，另取同版两份 CLI 的 max(A/R, R/A) 中位数为波动倍数。101 轮热编辑必须在两窗都快于两个单次基线，且中位比低于波动倍数的倒数。

## 从仓库根采样

Linux x86-64，Python 3.10+，`/proc`、GNU time、taskset。选两个不同物理核上的逻辑核，避免并发计时；把 `x` 指向支持常驻审阅的优化构建。第一行采样并计算，第二行只复核归档数据。

```sh
taskset -c 10,12 python3 -B -m experiments.stage159.perf series.csv --run "$x"
python3 -B -m experiments.stage159.perf experiments/stage159/perf/samples.csv
```

- `step=base/edit/alternate/fault/repair/undo` 每窗每题 12 轮，每轮一个进程，依次建立原设计上下文、发送两种正确编辑、注错、全量恢复、撤销全部草稿。撤销只查询原上下文，不是再次验证原始行为。
- `step=hot` 在同一进程中先建立上下文并发送第二种正确编辑，再交替切换两份正确草稿，`phase` 标明具体是哪一份。命令行与 V1 均带基线，原始工程和参考结果各自重新核对。
- `a/b/r/launch` 单位 ns，`launch` 仅在建基线时记录启动 V1 至返回进程句柄的用时。`peak_*` 单位 KiB，B 为请求结束时读取的累计 VmHWM；A、R 在前三轮针对相同输入另用 GNU time 各测一遍。首笔 V1 请求可能仍包含部分启动开销。

## 转发器首次请求复查

12 轮中第二窗最慢一笔 V1 请求达 30.489 ms。只对这项操作增加到每窗 101 轮，仍在三份独立程序上交错测量。每次均启动新的 V1 进程、只审阅原设计。另记录 V1 发送前后 `/proc/PID/schedstat` 中的 CPU 时间（`work`）和等待调度时间（`wait`）增量，单位 ns。评估一次抖动是否持续，保留原记录。复跑与查表：

```sh
taskset -c 10,12 python3 -B -m experiments.stage159.perf.first series-first.csv --run "$x"
python3 -B -m experiments.stage159.perf.first experiments/stage159/perf/first.csv
```
