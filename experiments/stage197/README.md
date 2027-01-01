# 第 186、197 阶段：GateMate 开源参考的分段成本

## 预登记

以 `f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c` 的[厂家合同](../../docs/studies/fabric-benchmark.md)为准。先量出[仓库锁定的开源参考](../../.github/targets/README.md)实际做了哪些工作、花了多久。受测 Xumi、输入与采集器取同一次 Actions 检出的修订。**只测外部流程**；没有核准为 UG1002 对应安装，不给厂家或原生流程记分。

- 采用[两份公开设计](../stage181/README.md)、原 CCF、CCGM1A1-FBGA324、10 MHz、router2 单线程、[原综合选项](../../extensions/gatemate/ccgm1a1/synth.ys)。逐次重新导出 Verilog 和映射表。4 位计数器复位优先、暂停保持、回绕，共 24 拍；2,048 × 10 位掩码存储共 4,125 拍，初始化 `(137*i+23) mod 1024`，只占一块 CC_BRAM_20K，13 次有效写、30 个写入位。逐拍核对 RTL、映射、布线和解码配置回放，复打包逐字节比较。核对 7 / 55 个引脚、4 / 44 个同域建立端点、逐脚 SDF、约束和实际关键路径；同域建立不达标即失败。互连仍借用布线图，保持、外部 I/O、板卡和完整签核均未测。
- 固定 Ubuntu 26.04 Actions 的[安装](../../.github/targets/install.sh)与[构建](../../.github/targets/build.sh)。两窗串行，分别绑定首尾可用核。每窗每设计 7 次，按 1、7、41 循环并在次窗移位，轮换设计顺序。每次使用新进程和新目录，复用工具安装、模型和数据库，不清磁盘缓存。逐次记录命令、种子、阶段墙钟、CPU、峰值 RSS、退出状态及失败，按窗与设计列中位数和最近秩 P95。不是两套独立副本的配对试验，不估算同版噪声。
- 单列导出、从 RTL 到映射网表、从映射网表到布线与时序报告、从配置文本到镜像文件。整程直接量到镜像关闭与到回放和结果核对结束；不靠相减推测 STA 用时。记录工具等待之外的开销。编译验证助手不计入逐次交付。失败、超时不删，不重试挑成绩。
- [FineMap 更正](https://tefantasy.github.io/docs/aspdac24_gpu_lutmap_updated_results.pdf)涉及未优化的 ABC；[竞赛](https://xilinx.github.io/fpga24_routing_contest/start.html)从已放置、部分布线起步。两者不是本流程的基线。按[固定 nextpnr 源码](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/common/kernel/command.cc#L342-L378)，不允许 `--no-tmdriv`、`--timing-allow-fail`，要求详细时序报告。按[PIR 反例](../../docs/studies/pir-regressions.md)分别注入未优化构建、只留最快种子、漏时序、无效时间、覆盖缩水、回放失败与超时；汇总器必须逐项拒绝，原始记录应重新通过。另对真实布线结果删一个端点再恢复，检查器应定位缺项。
- 缺版本、封装不符、工具故障或产物不全不得发布合格样本。该组不能代替手写 RTL、厂商校准、整机、九档、冷暖编辑、两窗 A/R/B 配对或独立互连恢复。未具备同等质量及计时条件时，不计算倍率。

## 在 Actions 复跑

在[无板卡工具准备](../../.github/workflows/targets.yml)的 GateMate 外部对照环境执行。保留 `XUMI_GM_ROOT` 下的 `sources`、固定程序、CCGM1A1 数据库与上游模型。使用该检出的 `target/release/xumi` 和全新输出目录。独立检查器依赖 Linux 的 `pidfd_open`、`wait4`、两颗可用逻辑核及安装步骤提供的 C++17 和 nlohmann-json。

```sh
out="$RUNNER_TEMP/evidence/stage197"
python3 -B -m experiments.stage197.gatemate "$XUMI" --out "$out"
```

先为本次检出的扩展生成锁，调用 `xumi physical plan` 核对模型、参数和命令。只运行[已审阅的命令](reference.py)，不执行报告里的命令。每次把映射回放放到镜像交付后，另加原始 RTL 回放。运行器上的 Python 只编排外部对照和检查，不是生产入口。

- `environment.json` 记检出与受测修订、程序报告的版本、包版本、第三方来源、CPU 和构建配方。构建身份以该次 Actions 的构建、缓存键和来源文件为据；配方不能证明任意外来二进制的优化级别。`preparation.json` 单列编译回放助手与验锁、预检的时间，不计入重复启动。
- `samples.jsonl` 保留全部轮次的命令、相对起点、墙钟、子进程 CPU、最大 RSS、状态和实际资源/时序。超时为每命令 180 秒。逐次目录为 `窗-轮次-设计`，含实际镜像、过程输出、日志和终点依据。检查原始报告、SDF、模型和逐拍结果需用完整附件。
- `attempts.json` 列各状态数量；失败、超时、缺样本或漏检故障不生成合格汇总。`rejected.json` 列实际注错和恢复。`summary.json` 按窗、设计分组。墙钟为 ns；累计 CPU 为各命令 CPU 之和，不含宿主 Python。峰值为各命令 `ru_maxrss` 的最大值（KiB），不是进程树同时驻留之和。每格 7 次，最近秩 P95 即最大值。

下载后可用**同一修订**从 `environment.json` 和 `samples.jsonl` 重新核对样本身份、命令、覆盖、质量字段和时间线，生成另一个汇总。此操作不运行工具或重验硬件。

```sh
python3 -B -m experiments.stage197.summary "$out" --out "$out/recomputed.json"
cmp "$out/summary.json" "$out/recomputed.json"
```

`source_to_image` 从 Xumi 源交给导出进程开始，到 gmpack 完成；`rtl_to_image` 从 Yosys 开始。`source_to_checked` 还包括解包、复打包、编译模型、四路回放和宿主核对；`outside_steps` 为此等待中不在工具调用内的时间。落盘计至命令关闭文件，不额外强制刷新磁盘缓存。留档拷贝和跨样本汇总在计时外。
