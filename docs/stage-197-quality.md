# GateMate：从厂家推荐套件到独立回读

**厂家推荐的是公开发行的 OSS CAD Suite，未指定唯一日构建。** [Cologne Chip 工具链页](https://www.colognechip.com/programmable-logic/gatemate/toolchain/)和 [UG1002，2026 年 5 月版第 7 页](https://www.colognechip.com/docs/ug1002-toolchain-install-latest.pdf#page=7)均指向 YosysHQ。按[厂家快速上手](https://colognechip.com/programmable-logic/gatemate/gatemate-toolchain-quickstart/)，Verilog 输入启用 LUT 树、禁用 MUX8，使用 nextpnr-himbaechel 的 router2，gmpack 生成配置。指南中的 Yosys 版本输出是示例，并非版本锁。

[预登记](../experiments/stage197/quality/README.md)选择 [2027-01-01 的 Linux x64 套件](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2027-01-01)及其[公开资产元数据](https://api.github.com/repos/YosysHQ/oss-cad-suite-build/releases/tags/2027-01-01)。这一路保持原始工具和数据库；不继承[旧参考](stage-197.md)为适配回放而另外禁用加法器、MUX4 和乘法器的设置。旧参考的结果不计入新的配对。

## 两边如何用同一个预期检查

[运行器](../experiments/stage197/quality/run.sh)按两份原包 A/R 和原生 B 在同一台主机串行轮换。两边同用 CCGM1A1-FBGA324、原引脚、10 MHz 和 1、7、41 三个种子，交付 4 位使能计数器和 2,048 × 10 位掩码 RAM。板级烧写、电气与启动未测。

[镜像读取器](../experiments/stage197/quality/replay.py)从输出和 RAM 引脚向驱动端追溯，不借用生产方的布局与连线。原始连线和配置选择取自 [Peppercorn 1.15](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/die.py#L3463-L3614)，独立复算路径极性、相邻算术线、半树输入、触发器采样沿、RAM 实际半块及初值。使用[公开单元模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v)和独立测试台核对[计数器](../experiments/stage181/pulse_count_tb.v)与[存储](../experiments/stage181/masked_bank_tb.v)。恢复范围是实际使用的原语和连接；遇到无法核实的模式保留首错。

## 哪些结果可比较

两侧从原始 Xumi 到镜像、到独立回放后的等待直接计时。外部综合含 RTL 读取及映射文件写入，布局布线含芯片数据库、打包、时序和配置文本写盘。原生生产为一次完整 CLI；[分段探针](../experiments/stage197/quality/probe.rs)另进程使用同一 PIR 接口复算，以网表、布局、时序和镜像核对实际 CLI。探针成本不能直接与工具进程时间相除。

[判胜条件](studies/fabric-benchmark.md#怎样才叫快过厂家)还要求同等物理质量。两边采用相同的时钟约束不等于采用相同的时序模型。原生同域估计使用理想时钟；仍需可对齐的建立与保持、I/O、时钟偏斜、未约束路径和资源限制。当前只筛查新进程全量流程，每窗 7 组；九档策略校准、独立手写 RTL、常驻与增量、完整系统和正式判胜样本另验。
