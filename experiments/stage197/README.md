# 第 186、197 阶段：GateMate 开源参考的分段成本

## 预登记

以 `f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c` 的[厂家合同](../../docs/studies/fabric-benchmark.md)为准。先量出[仓库锁定的开源参考](../../.github/targets/README.md)实际做了哪些工作、花了多久。受测 Xumi、输入与采集器取同一次 Actions 检出的修订。**只测外部流程**；没有核准为 UG1002 对应安装，不给厂家或原生流程记分。

- 采用[两份公开设计](../stage181/README.md)、原 CCF、CCGM1A1-FBGA324、10 MHz、router2 单线程、[原综合选项](../../extensions/gatemate/ccgm1a1/synth.ys)。逐次重新导出 Verilog 和映射表。4 位计数器复位优先、暂停保持、回绕，共 24 拍；2,048 × 10 位掩码存储共 4,125 拍，初始化 `(137*i+23) mod 1024`，只占一块 CC_BRAM_20K，13 次有效写、30 个写入位。逐拍核对 RTL、映射、布线和解码配置回放，复打包逐字节比较。核对 7 / 55 个引脚、4 / 44 个同域建立端点、逐脚 SDF、约束和实际关键路径；同域建立不达标即失败。互连仍借用布线图，保持、外部 I/O、板卡和完整签核均未测。
- 固定 Ubuntu 26.04 Actions 的[安装](../../.github/targets/install.sh)与[构建](../../.github/targets/build.sh)。两窗串行，分别绑定首尾可用核。每窗每设计 7 次，按 1、7、41 循环并在次窗移位，轮换设计顺序。每次使用新进程和新目录，复用工具安装、模型和数据库，不清磁盘缓存。逐次记录命令、种子、阶段墙钟、CPU、峰值 RSS、退出状态及失败，按窗与设计列中位数和最近秩 P95。不是两套独立副本的配对试验，不估算同版噪声。
- 单列导出、从 RTL 到映射网表、从映射网表到布线与时序报告、从配置文本到镜像文件。整程直接量到镜像关闭与到回放和结果核对结束；不靠相减推测 STA 用时。记录工具等待之外的开销。编译验证助手不计入逐次交付。失败、超时不删，不重试挑成绩。
- [FineMap 更正](https://tefantasy.github.io/docs/aspdac24_gpu_lutmap_updated_results.pdf)涉及未优化的 ABC；[竞赛](https://xilinx.github.io/fpga24_routing_contest/start.html)从已放置、部分布线起步。两者不是本流程的基线。按[固定 nextpnr 源码](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/common/kernel/command.cc#L342-L378)，不允许 `--no-tmdriv`、`--timing-allow-fail`，要求详细时序报告。按[PIR 反例](../../docs/studies/pir-regressions.md)分别注入未优化构建、只留最快种子、漏时序、无效时间、覆盖缩水、回放失败与超时；汇总器必须逐项拒绝，原始记录应重新通过。另对真实布线结果删一个端点再恢复，检查器应定位缺项。
- 缺版本、封装不符、工具故障或产物不全不得发布合格样本。该组不能代替手写 RTL、厂商校准、整机、九档、冷暖编辑、两窗 A/R/B 配对或独立互连恢复。未具备同等质量及计时条件时，不计算倍率。
