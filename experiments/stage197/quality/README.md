# 在同一台运行器交付 GateMate 镜像

## 预登记

起点 `d6a99eff659fb8f3a367d72d54a9f03e239aed9fc6531c39aa3983c4e5d5eca5`。[旧参考](../../../docs/stage-197.md)使用自行选择的版本，回放借用了布线图。此处另测 [UG1002，2026-05 第 7、10～12 页](https://www.colognechip.com/docs/ug1002-toolchain-install-latest.pdf#page=7)和[厂家 Quickstart](https://colognechip.com/programmable-logic/gatemate/gatemate-toolchain-quickstart/)所指的 [OSS CAD Suite 2027-01-01](https://github.com/YosysHQ/oss-cad-suite-build/releases/tag/2027-01-01) Linux x64 原包。厂家推荐套件及调用，未指定此日期；发布日期由本轮冻结。以 GitHub 发布资产 982600513 的原长 683,378,009 字节和发布摘要验收传输。禁止以系统或仓库版程序顶替。

- A、R 各用同一原包独立解压的程序。输入为同次 Xumi release 导出的未映射 RTL，显式顶层，`read_verilog -sv`、`synth_gatemate -luttree -nomx8`，CCGM1A1、原 CCF、10 MHz、router2、单线程、详细报告及 SDF，gmpack 默认完整镜像。记录工具版本、参数、种子、资源与缺项。原版 Yosys 的 `-noaddf`、`-nomx4`、`-nomult` 不带入本轮。
- B 用同一 Xumi 构建、原工程、经 CCF 逐位核对的 FBGA324 引脚和同一频率，在无 EDA、脚本和仓库的环境执行原生 `implement`。另从相同源码编译探针，用独立进程复算映射、布线、时序和配置镜像，核对实际网表、布局、时序与字节。探针不计入 CLI 等待，不能当作 CLI 内部阶段或直接判胜。
- 每臂每轮均只从最终镜像和独立的 Peppercorn 原始连线与模型还原电路，不能读生产布局、网表或配置文本决定连接、极性和初始化。沿用[181 的独立预期](../../stage181/native/README.md)：计数器 24 拍，复位优先、暂停、回绕；掩码 RAM 4,125 拍，遍历 2,048 × 10 位存储、13 次有效写、30 个位，含边沿内部探针。故意互换计数器最低两位的外部对应关系，应在第 1 号更新后拒绝，恢复应成功。另拒绝损坏帧。若厂商启用独立模型未覆盖的模式，保留原图像、首差与实测时长，判该格不可比；不得静默改用旧回放或关闭硬件能力。
- [两窗](../../../docs/studies/fabric-benchmark.md#怎样才叫快过厂家)各取 7 组，种子 1、7、41，轮换 A/R/B 顺序、设计与逻辑核。逐项记录新进程墙钟、CPU、峰值、交付状态，包含失败与超时。分别核对两侧的时钟约束、实际端点、物理资源与逐沿行为。缺同等签核、同档标定或配对条件时，保留观测值，不计算领先倍数。未测的九档、常驻增量、完整系统和保留题不能借本轮结项。
- [PIR 反例](../../../docs/studies/pir-regressions.md)：保留所有种子，缺行、关闭时序驱动、失败或缺实际独立回放不得进入有效配对。工具正常退出不代替行为检查；时序只报同域建立估计，不得补造保持、I/O 或完整角覆盖。

## 手动测量入口

使用 Ubuntu 26.04 x86-64 Actions 主机，按 [native](../../../.github/targets/README.md) 的 GateMate 步骤准备数据、独立原始器件连接、gmunpack、Icarus 及数字模型，构建当前提交的 release Xumi。保持 `XUMI_GM_ROOT` 只供检查器使用。

```sh
bash experiments/stage197/quality/run.sh "$XUMI" "$DATA_ROOT" "$RUNNER_TEMP/evidence/stage197-quality"
```

脚本从官方链接下载固定公开版本并校验，解包两次，在临时目录中从 HEAD 源码编译独立探针。下载、编译、解包不计入逐次交付。原生软件只收到原电路、约束与纯器件数据。每个外部样本显式选用本臂的绝对程序路径和套件优先的 PATH，未使用旧版综合脚本。每轮保留 `samples.jsonl` 的命令、质量和资源，附件每臂、设计、种子保留首次原始结果及首个失败结果。查看 `failed-*/error.log`、`decode-error.log` 和 `decoded/reference.log` 定位首差。工具失败、错误产物和独立回读失败均不能通过验收。

- `wall_ns`：完整源码到镜像。A/R 含导出，另列 `rtl_to_image_ns`；各阶段由 Linux wait4 记录进程 CPU 与 RSS。B 按 [186 的隔离方式](../../stage186/benchmark/README.md)在沙箱内用 GNU time 直接量取 Xumi 进程资源，外层墙钟包含沙箱启动。两侧均以进程关闭文件为准，不强制刷新缓存。
- `through_replay_ns`：从交付开始至独立解码和逐拍验证完成；`decode_ns` 为后者自身耗时。完整报告的宿主核对、再次进行的探针与故障回放不计入这两个字段。
- `probe`：原生独立复算的前端、建图和索引、映射、放置布线、配置复查、时序、打包写盘。执行顺序与原生 schema 1 一致；逐项和厂商过程的输入、输出、时序及序列化义务有差异，不是可判胜的分段比较。
- `summary.json`：每窗每设计分臂统计，保留失败计数；`faults.json`、`rejected.json` 分列镜像故障和记录故障。查看[适用范围](../../../docs/stage-197-quality.md)后再解释各段等待。

## 只复核首行 CPE 的边缘输入

在已完成 GateMate `native` 的 `data.sh reference`、安装和完整历史检出的同一类 Actions 主机上，不必重建套件或原生程序：

```sh
python3 -B -m experiments.stage197.quality.edge "$RUNNER_TEMP/evidence/edge"
```

使用当前提交中[首轮归档](../evidence/53179155572)的三个外部 RAM 镜像，测试台和引脚表锁定在原始生产修订 `7ecc6964`。检查本次读取器能否从每份原件恢复 (101,1) 的底部选择器及其上游，回放 4,125 拍，再删掉实际激活的选择字段，验证拒绝和恢复。这里只验读取器，不计入两窗。
