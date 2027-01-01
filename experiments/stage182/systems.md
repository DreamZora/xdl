# 182 大工程执行片段复用

按[总判据](README.md)分别运行三个原尺寸工程。预期由 [32 份位队列](../stage111/cases.py)、[分桶与异步排队模型](../stage102/stream/oracle.py)及[分块矩阵日历](../stage102/tensor/reference.py)给出。使用当前检出的源、库与实际请求，不改历史程序或数据。每个增量请求与一次新的普通 V1 请求比较完整轨迹、实际引擎和诊断，并独立逐行核对输入预期、首差、成功前缀和计数。每个工程在同一常驻进程里切换设计或激励，错误后退回第一份成功的设计。不能只凭 `rebuilt` 和 `plan_reused` 判定局部执行片段命中。

- **千实例。** `32 × 32` 个状态独立的 `hold_bit`。每次成功必须完成 16,384 拍。互换 0、1 路的输入、使能和预期，所有执行片段继续复用，结果也要相应变更。只改寄存器使能等价写法再重放；把初始设计的相邻两路输入接反，第 33 拍沿后 `delayed` 应为 1、实为 2。
- **三时钟。** 两端各 64 个桶、队列深度 16，分别执行 24,576 个显式事件。原版共接受 3,376 笔、交付 3,344 笔、取消 32 笔；新增对 0x11 的转义后分别为 3,366、3,334、32。覆盖同时沿、停钟和复位。只改转义叶后，两个采集端的队列、桶和采样支路保持复用。去掉发送握手中的就绪条件，第 29 个事件 `last_tx` 应为 0、实为 1。
- **N5。** 以 [NVDLA 原始输入](../n5/README.md)驱动 [Xumi 外积阵列](../stage102/tensor/README.md)。固定 84×1,375×25、8×7 阵列、8 个银行、4 级输入流水。每次成功须完成 66,309 拍；最后一笔等 7 拍，在第 66,034 拍写回。按 275 个地址的乱序扫描重组 2,100 个 INT32，量化后逐字节核对 24,576 字节和 CRC32 `3d870ff3`。私有乘法叶将带符号全积改为无符号积和符号修正，独立存储和延迟支路不重编。只把完成条件从末项握手改成看见末项，第 66,027 拍沿后 `finished` 应为 0、实为 1。这里只运行外积系统，不据此宣称执行了整片 NVDLA。

## 复跑

GitHub Actions 的 Ubuntu 26.04 x86-64 运行器使用完整 Git 历史、Python 3.11+、bubblewrap、binutils、GNU Make、GCC/G++、Clang、JDK 21、Perl 的 XML::Parser、XML::Simple、YAML、Capture::Tiny 和 curl。宿主需有 `python` 指向 Python 3。只让可信程序进入无 Python、无仓库、断网的隔离环境。

先按 [N5 原始协议与取数条件](../n5/README.md#复测)核对上游许可。只在已授权、`target/n5` 尚不存在的运行器上显式取数，调用仓库原 `--prepare`，核验锁定归档、许可证、配置、数据和由上游转换的 `trace.bin`。仅保留审计摘要，不分发上游文件、激励或返回轨迹。已有完整输入时省去第一条命令。只运行 Xumi 与三组独立预期，不需要另建 Verilator 程序。

```sh
bash experiments/stage182/systems_inputs.sh
python3 -B -m experiments.stage182.systems "$xumi" --out "$RUNNER_TEMP/systems.json"
python3 -B -m experiments.stage182.systems "$jit" --orc --out "$RUNNER_TEMP/systems-orc.json"
```

`--orc` 只请求 ORC，省略时只请求解释器。必须先分别准备可信的两个构建。报告独占创建。此处仿真计入完整轨迹核对，不给出性能排名。
