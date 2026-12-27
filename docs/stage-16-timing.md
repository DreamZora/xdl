# 第 16 阶段的层次时序展开

## 运行前登记

沿用[第 16 阶段判据](roadmap.md#第-12-至-18-阶段执行顺序)和[N4b 容量实验](stage-n4b-scale.md)，基线为 `f3d6050` 的默认 release。只考察 L0 约束绑定、拒绝和报告，保持 65,536 条实例路径、16 MiB 路径名、65,536 个已约束时钟引脚和 65,536 条子约束的四项保护。没有仿真引擎、STA 或器件质量结论。

[冻结负载](../experiments/timing_scale/__init__.py)从生成源码独立枚举以下两个工程的声明顺序，逐实例、逐主钟核对 Timing IR 报告。

- N4b 用原轮询固件与镜像，1,007 套有 65,518 条子路径和 43,364 个时钟引脚。增加到 1,008 套为 65,583 条路径。第 65,537 条应在 `ConvDma.xdl` 第 64 行的 `Fabric.p62.p15.dma.engine` 拒绝，保留 `E_LIMIT` 和主位置，核对增强后的实例名及实际工作量。拒绝不能算作展开成功。
- 深 11 层的双分支树有 4,094 条路径，2,048 个叶子各检查 15 条显式波形和 1 条频率要求。给最后一个叶子增加 11 ns 约束，预期 `last.xdlt` 第 2 行 `E_TIMING_CONFLICT`，关联到 10 ns 主钟。另测一份定义接不同主钟、不同特化、模块与路径约束交错、同引脚多域和四项保护的独立边界。

用 V1 交错比较原版与候选。10 ns 与 100 MHz 等价编辑必须重新绑定，常驻版重建 0 份硬件。插入故障后撤回，核对与独立冷进程相同的诊断、完整报告和上次成功快照。检查、拒绝、恢复与完整报告分别计量。冷进程计启动，暖进程保留最近成功构建。记录保存到响应解码的时间、独立复核完整报告的时间、Linux 进程内存高水位和程序摘要。编辑 101 对，昂贵报告至少 7 对，附逐轮样本和 P50/P95。同机交错重复原版估计噪声。全程沿用 3 GiB 地址空间限制。

~~~sh
cargo test --locked --test timing_scale --test timing_hierarchy
cargo test --locked --release --test expansion_limits timing_sites_names_and_constraints -- --ignored
python3 -m experiments.timing_scale --baseline target/next/baseline --compiler target/release/xdl --quick --json target/timing-scale.json
~~~

完整测量去掉 `--quick`，需 Linux 和 Python 3.10+。
