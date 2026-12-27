# 第 23 阶段的时序展开容量

## 运行前约定

接续[第 16 阶段](stage-16-timing.md)，以 `fe1fd44` 默认 release 为基线。只改变层次时序展开，保护不变。沿用[同一 N4b 生成器与源码枚举](../experiments/timing_scale/__init__.py)，10 ns 主钟等价改为 100 MHz。1,007 套的 65,518 条子路径应按序报告 43,364 个引脚。1,008 套仍应在 `ConvDma.xdl:64:14` 的 `Fabric.p62.p15.dma.engine` 报 `E_LIMIT`，此时计入第 65,537 条路径和第 2,491,349 个路径名字节。比较完整诊断，失败不发布快照，切回须复用原结果。

拟省去确定超限时注定丢弃的逐实例分配。仅在没有子级约束且每子定义最多一个域时，路径数和字节数足以确定首错。用早于路径超限的引脚超限、外置冲突和模块内要求验证回退。无约束的大图仍可跳过时序展开。保留四项上限，拒绝不计容量成功。

用 V1 交错测冷暖改钟、超限与恢复，报告 P50/P95 和编译器峰值，分开验收整份报告。每进程 3 GiB 地址空间。复核入口为 `cargo test --locked --release --test timing_preflight --test timing_scale -- --include-ignored --test-threads=1` 和 `python3 -m experiments.stage23timing --baseline target/p20/baseline --compiler target/p20/default/release/xdl --json target/timing23.json`，需要 Linux 和 Python 3.10+。
