# 在同一台运行器交付 GateMate 镜像

## 预登记

起点 `d6a99eff659fb8f3a367d72d54a9f03e239aed9fc6531c39aa3983c4e5d5eca5`。[旧参考](../../../docs/stage-197.md)使用自行选择的版本，回放借用了布线图。此处另测 [UG1002，2026-05 第 7、10～12 页](https://www.colognechip.com/docs/ug1002-toolchain-install-latest.pdf#page=7)和[厂家 Quickstart](https://colognechip.com/programmable-logic/gatemate/gatemate-toolchain-quickstart/)所指的 [OSS CAD Suite 2027-01-01](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2027-01-01) Linux x64 原包。厂家推荐套件及调用，未指定此日期；发布日期由本轮冻结。以 GitHub 发布资产 982600513 的原长 683,378,009 字节和发布摘要验收传输。禁止以系统或仓库版程序顶替。

- A、R 各用同一原包独立解压的程序。输入为同次 Xumi release 导出的未映射 RTL，显式顶层，`read_verilog -sv`、`synth_gatemate -luttree -nomx8`，CCGM1A1、原 CCF、10 MHz、router2、单线程、详细报告及 SDF，gmpack 默认完整镜像。记录工具版本、参数、种子、资源与缺项。原版 Yosys 的 `-noaddf`、`-nomx4`、`-nomult` 不带入本轮。
- B 用同一 Xumi 构建、原工程、经 CCF 逐位核对的 FBGA324 引脚和同一频率，在无 EDA、脚本和仓库的环境执行原生 `implement`。另从相同源码编译探针，用独立进程复算映射、布线、时序和配置镜像，核对实际网表、布局、时序与字节。探针不计入 CLI 等待，不能当作 CLI 内部阶段或直接判胜。
- 每臂每轮均只从最终镜像和独立的 Peppercorn 原始连线与模型还原电路，不能读生产布局、网表或配置文本决定连接、极性和初始化。沿用[181 的独立预期](../../stage181/native/README.md)：计数器 24 拍，复位优先、暂停、回绕；掩码 RAM 4,125 拍，遍历 2,048 × 10 位存储、13 次有效写、30 个位，含边沿内部探针。故意互换计数器最低两位的外部对应关系，应在第 1 号更新后拒绝，恢复应成功。另拒绝损坏帧。若厂商启用独立模型未覆盖的模式，保留原图像、首差与实测时长，判该格不可比；不得静默改用旧回放或关闭硬件能力。
- [两窗](../../../docs/studies/fabric-benchmark.md#怎样才叫快过厂家)各取 7 组，种子 1、7、41，轮换 A/R/B 顺序、设计与逻辑核。逐项记录新进程墙钟、CPU、峰值、交付状态，包含失败与超时。分别核对两侧的时钟约束、实际端点、物理资源与逐沿行为。缺同等签核、同档标定或配对条件时，保留观测值，不计算领先倍数。未测的九档、常驻增量、完整系统和保留题不能借本轮结项。
- [PIR 反例](../../../docs/studies/pir-regressions.md)：保留所有种子，缺行、关闭时序驱动、失败或缺实际独立回放不得进入有效配对。工具正常退出不代替行为检查；时序只报同域建立估计，不得补造保持、I/O 或完整角覆盖。
