# 一次改动到独立检查通过

[定点乘加](../README.md)的每次成功请求必须用同一份 SystemVerilog 测试台核对全部 256 步。先安装各语言前置依赖和 GNU time、timeout、Icarus，避免其他计时和大型构建，选两个不同物理核心。以空输出目录运行。先加 `--pilot` 可核对一组冷启动和两对参数变化；试跑不能合并进正式样本。

```sh
taskset -c 10,12 python3 -m experiments.stage94.measure target/stage94/window
python3 -m experiments.stage94.measure.summary target/stage94/window/samples.csv
```

- 顺序执行，每轮轮换语言起点，不并发。JVM 的 `ActiveProcessorCount`、firtool 的线程数及 Veryl 的 `RAYON_NUM_THREADS` 均为 2。记录逻辑核亲和性所用的命令和 1 分钟负载，固定核不意味着隔离系统后台任务。
- **7 组全量构建**。同一 mac1 参数，依次从原文构建、交换乘数顺序、将端口 xa 改名 lhs、在乘法表达式引用未定义的 missing_input、恢复原文。每种编辑从原文生成。公有端口改名同步改具名测试台连接。Scala 每次从空类目录编译，随后新 JVM 展开。Veryl 和 XDL 用新进程生成，依赖已安装，不清系统页缓存。
- **每语言一条首次请求、101 组交错改参**。Scala 复用编译过的两份类及常驻 JVM，Chisel 仍调用外部 firtool。XDL、Veryl 使用 CLI，每次重启进程。先对 mac1 预热，再以 mac0、mac1 为一组交错运行。每一档分别汇总。该比较针对已实现的机械用法，未覆盖 XDL V1 常驻、sbt 增量编译或 IDE。
- **指标**。在保存源码、参数或准备请求后启动计时，`generate_us` 截至拿到 SV 或首次读到含出错名称的诊断行。诊断另须非零退出且未产生新输出。成功时 `compile_us`、`run_us` 分别到 Icarus 编译及 vvp 测试结束。`checked_us` 自计时开始至完整轨迹验收。包括子进程启动、GNU time 和编排成本。峰值为生成阶段子进程的最大 RSS，常驻 JVM 从 /proc 读累计 VmHWM。峰值不累加、不含整个工具链的同时驻留量。
- 试题、提示、样本量、文档权限没有按人因试验随机化。以上样本均为机械重放，不能估计 AI 或人类的修改效率。
