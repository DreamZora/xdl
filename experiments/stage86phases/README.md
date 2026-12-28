# 86b　两套系统的 V1 编辑分段

沿用 [86a](../stage86edits/README.md) 的 R6c pipe/race、N4b irq。目标是定位每步占用，决定是否值得先缩小失效范围。保留原 RC2 程序和检查强度。跨包选择与未保存文档在编辑器工作负载另测。本组不引入磁盘缓存、并行、自动引擎选择或语言变更。

## 采集前约定

分开排两个逻辑 CPU 的窗口。每窗每套系统各测三列，正式 RC2 静态程序、同一文件的第二次独立运行、在 `target/` 内从 RC2 冻结源码离线构建的诊断程序。三列用独立文件、独立常驻 PID，分别与每次新启的干净进程对照。每个常驻进程先接收一次完整请求，之后连续 101 轮，每轮 11 步。保持 86a 原顺序、交替新进程与常驻先后。三列顺序按六种排列轮换。每窗每套系统每列共 2,223 份回复。正式结果不删慢轮次或省略错误撤销。

- 在计时外逐列独立比较新进程、常驻 V1 和 CLI 的来源图、签名、双 RTL 与诊断。计时中校验每个成功、首错、撤销与修复，逐拍复核所有预期值、失效集合和重用标记。同期三列同模式的回复必须逐字节相同。两窗的工程、快照、产物和全部回复要与 86a 原始记录相符。
- 记录客户端从保存或提交到完整回复、到验证完成的 P50、最近秩 P95、子进程的 CPU、调度等待和峰值。另存三列按轮配对的响应差异与同版噪声。不含退出，未清系统文件缓存，不强制落盘。新进程的创建调用与实际到达 V1 读循环的区间有重叠，分别报告。
- 只有诊断副本加单调时钟。从收到整行到响应 flush，连续互斥地计入请求、文件、依赖、硬件遍历、时序、发布、产物、模型、激励解码与检查、执行、比对、编码和返回。记录实际进入次数，失败不计建模或执行，六拍不得缺拍。探针通过标准错误回传分段。客户端读完标准输出后停止响应计时。诊断列先收计时记录再做独立校验。
- 用诊断副本各请求的逐样本分组之和比较 P50，核对两窗排序。常驻有效修改的重建、建模和执行分别比较。检查、首错、撤销、修复和新进程不能混成一项。若两窗排序不同或差异接近同版波动，保留不确定性。端到端只引用未插桩 RC2，诊断分段不用于估算提速。未覆盖完整固件、硬件、ORC、持久缓存或并行收益。

### 正式采集前的冒烟与修正

第一次两轮短测同核交替运行。当客户端先验证标准输出再读取诊断行时，子进程可能在发完回复后被切走，迟至验证之后才记录 flush。90 次探针请求有 69 次打点晚于客户端收到完整行，最大差 0.920 ms。调整为记录完整回复时刻后，立即阻塞收取诊断行，再验证输出。保留响应到达至 flush 的正差 `after_read` 和反向差 `after_flush`。两项仅作观测，不加进连续分段。诊断列的 `checked_ns` 包含收取探针行的时间。原版与同版对照的端到端口径不变。短测不并入正式数据。

第二次两轮短测沿用上述修正，90 次探针请求中最大正差降至 0.008 ms。两套系统的三列输出均与 86a 逐字节一致。

## 从仓库根复测

需要 Linux x86-64、Python 3.14、Git 中的指定修订、Rust 1.99 及已缓存的锁定依赖。请指定空闲的 CPU 与尚不存在的输出目录，两个窗口分开运行。以下示例使用从 RC2 归档解出的静态文件。构建只提取冻结修订的 Cargo 输入、Rust 源码和例程，补丁仅应用到 `target/` 下的新副本。只在该副本为原有 rustix 依赖打开 time 特性，沿用原锁文件。

```sh
python3 -m experiments.stage86phases.build target/p86phases/new
python3 -m experiments.stage86phases --compiler target/p83build/one/dist/kit/xdl \
  --probe target/p86phases/new --cpu 10 --out target/p86phases/a
python3 -m experiments.stage86phases --compiler target/p83build/one/dist/kit/xdl \
  --probe target/p86phases/new --cpu 12 --out target/p86phases/b
python3 -m experiments.stage86phases --check target/p86phases/a
python3 -m experiments.stage86phases --check target/p86phases/b
```

`--rounds 2` 可作冒烟，`--check` 只接受 101 轮。复验固定[诊断程序及补丁摘要](probe.json)和[原版实包](../stage86edits/__init__.py)。每一列均按 86a 的独立预期检查回复，再按同一模式、同一步与 [86a 原始回复](../stage86edits/rc2/)逐字节对照。

## 怎样读分段

原始 `trace` 五项依次为 V1 开始等待读入、收到整行、flush 返回的单调时钟绝对值，各段累计纳秒数、进入次数。数组顺序见 [PHASES](./__init__.py)。父子都取 Linux CLOCK_MONOTONIC。新进程的 `startup` 从调用 Popen 前到就绪，包含调度和初始化。常驻首次预热不参与统计，其余请求不再启动。`receive` 从新进程就绪或常驻保存完成到服务端取得完整行。`service` 是从收到整行到 flush 打点的下列六组之和。每组先逐请求求和，再求百分位。不同列的百分位不能相加。

| 组 | 诊断副本的范围 |
| --- | --- |
| inputs | 请求解码与路径检查、源码及镜像和激励读取、库选择、别名检查、源索引与失效传播。两套系统用显式源文件，不触发包搜索 |
| build | walk 遍历，含解析、展开、重建或导入已检查定义。随后做时序检查或复用、发布快照并释放旧快照。编译失败在 walk 返回，不发布 |
| model | expand 取得或展开顶层仿真图，program 编译或取回执行计划，state 包括解释器检查、状态与输出槽初始化 |
| vectors | 解码六行并验证预期端口。含末次 EOF 探测。另计沿前与沿后预期比对 |
| execute | 六次 step_into，含输入检查、状态推进和采样 |
| output | render 按需生成来源图，encode 写观察行，reply 收尾、析构、诊断、封装回复并写入管道到 flush |

`probe_pct` 与 `repeat_pct` 是两列相对同期原版的逐轮完整响应耗时变化百分比的中位数，`noise_pct` 是同版逐轮变化绝对值的中位数。每步均保留三列的 P50、P95、中位绝对偏差、调度等待和收到回复后观测的 VmHWM。原始样本中的 `spawn_ns` 仅为 Popen 调用，`response_ns` 和 `checked_ns` 从保存或提交起算。

## 两窗离线复核

[第一窗](first/) 和 [第二窗](repeat/) 各含一份原始压缩记录和一份可重算摘要。摘要中 `composition` 是采集后加的统计项。分母为本次请求的 `service`，先逐请求计算每组占比，再按同一系统、步骤和模式取中位数。`build_model` 合计构建和建模，`walk` 仅取构建中的硬件遍历。两项次数按逐请求严格大于计算。

```sh
python3 -m experiments.stage86phases --check experiments/stage86phases/first
python3 -m experiments.stage86phases --check experiments/stage86phases/repeat
python3 -m unittest discover -s experiments/stage86phases -t .
```

十项检查包含两窗重算、同版校验、交替顺序、进程混用、启动时刻、失去一拍、故障后虚构执行、漏计时段、缺失恢复和回复不一致。见[分析与局限](../../docs/stage-86b.md)。
