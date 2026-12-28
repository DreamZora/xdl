# 87a　计数器常驻请求的分段核对

按[第 83 阶段追加两窗](../stage83legacy/README.md#首轮后另列的两项诊断)固定 RC1、RC2、输入及 CPU 10、12。每窗每种模式 12 轮，六种顺序各两轮，每轮含 RC1、RC2、重复 RC1。模式顺序也按六种排列轮换。每个进程先用一行输入建计划，然后只测第二次复用请求。客户端和单线程程序绑同一逻辑核。共同检查 24,578 行的逐字节轨迹、执行引擎、检查总数和复用字段。另在计时外向两处预期注错，验证首差、完整前缀和恢复。

1. 原始静态程序走默认 V1 缓冲回复。另测同程序现有的 `stream_trace`，只改变输出封装和写出时机，保留相同的观测和错误。测请求写入至首字节、首字节至整行及总墙钟，另读子进程调度 CPU 和排队时间。首字节经 Python 管道缓冲，尾段包含被唤醒与拷贝的开销。流式路径的尾段还包括后续运行，不能当作纯传输。
2. 在临时 Git 副本以相同静态选项插桩，默认 V1 从读到请求行开始标记连续墙钟区间。`load` 包含请求解析和读文件。`model` 到复用计划确认。`decode` 包括按行读取和 JSON 解析。`validate` 检查预期端口。`step` 执行并采样。`compare` 检查预期值。`encode` 编码单行。`collect` 包含行销毁与追加缓冲。`frame` 含结尾、字段和拼数组。`raw` 含 UTF-8 和 RawValue 的 JSON 核验。`send` 包含写入、释放与刷新。计时调用和调度开销均留在样本中。只以原程序判断端到端变化，分段仅用于定位。
3. 分别取逐轮 RC2 / RC1 减一的中位数和重复 RC1 相对 RC1 绝对偏差的中位数。两窗同向且均超过对应波动，另查换参考后的方向及子进程 CPU。要把差异归因于某一段，还需实包对照方向一致、插桩后整体复现及该段差异稳定。仅有耗时占比时按热点线索处理。旧第 74 阶段离线探针单列，不能归并到 V1 时间。P95 为 12 次中的最大值，单列峰值和主机干扰。

## 运行

从仓库根使用 Linux x86-64、完整 Git 历史、Rust 1.99、Python 3.14、离线 Cargo 依赖及两份[原始安装](../stage83legacy/README.md)。探针在指定的新目录中构建。复算无需 Rust 和原程序。

```sh
python3 -m experiments.stage87counter.build target/stage87a
python3 -m experiments.stage87counter target/stage87a \
  target/deliver/rc/dist/kit/xdl target/p83build/one/dist/kit/xdl \
  --out target/counter87-samples.json.gz
python3 -m experiments.stage87counter.report target/counter87-samples.json.gz
python3 -m unittest discover -s experiments/stage87counter -t .
```
