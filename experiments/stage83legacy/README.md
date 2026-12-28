# 83　保留首次候选原库与第 74 阶段完整对照

本组补全[验收单](../../docs/release-checklist.md)第 77 阶段原有范围。使用可信的本地完整仓库、Linux、Rust 1.99、Python 3.14、LLVM 21、GNU time、Icarus、Yosys 0.52、OpenSTA 和[三角 Liberty](../../docs/stage-67area.md)。从仓库根运行，提供预览、RC1、RC2 三个实际安装工作目录。保留 tree、dist、default、jit 与 f45.json。rev 为完整 RC2 修订，work 必须为新目录。

```sh
set -eu
run=experiments/stage83legacy
sh "$run/library.sh" "$preview" "$rc1" "$work"
sh "$run/recheck.sh" prepare "$work" "$rc1" "$rc2" "$rev"
sh "$run/recheck.sh" measure "$work" "$rc1" "$rc2" "$rev"
python3 -m experiments.stage83legacy.check "$work" "$rc2/dist/report.json" --archive "$archive"
python3 -m experiments.stage83legacy.check "$archive" "$rc2/dist/report.json"
```

- 先核验预览、RC1 的实际包和程序，检出 `67380794` 的[原始第 75 阶段](../stage75/README.md)，重跑 45 个签名、XStored 五组、14 套回归、FFT 和随包样例。结果与原版 RC1 应逐字节一致。[RC2 库修正](../stage83mig/README.md)单独验收。
- prepare 可以在旧版原库开始后并行。两份探针只修改[既定的计时位置](../stage74probe/README.md)。核对两份对应修订的完整 Rust 源码摘要、实际探针、完整四组系统、14 组轨迹和故障、面积及三角时序。
- measure 等待构建、EDA 和其他性能试验结束后单独运行。沿用[原 14 组](../stage74/README.md)交错顺序，每组 7 轮，RC1、RC2、重复 RC1，逻辑核 9～12。实测 CLI、常驻、内核、双 RTL 交付与四格式交付。每个指标的配对变化中位数如超过同轮重复 RC1 绝对偏差中位数，在 CPU 10 单独再跑 7 轮。同向重复标记风险，保留首轮及复测。另核对 10 个映射变体。每次执行均比对源码、输入和响应。
- 在 CPU 10 另跑两组[连续编辑](../stage74edits/README.md)，分别比较 RC1 与 RC2、RC1 与自身，每组 101 轮。按原统计方法保留每个步骤的 P50、P95、重新构建数量、首错位置及修复行为。沿用原始尾部复查线，单次超限单列。
- 此处为旧方法的全项复核。短耗时和主机干扰会影响测量。原始高水位带启动器影响，[双窗口与独立峰值](../stage83rcperf/README.md)另测。不能由单轮结果宣称加速。

若旧库仅在 Products_A65_B65/group 的 `vvp` 回放达到 150 秒且其余 13 套报告完整，保留原目录，在负载下降后执行 `sh "$run/retry.sh" "$preview" "$rc1" "$work"`。仅允许这个已知错误触发补跑。脚本核对原报告、程序和源码，在新目录按原 4 个任务、原时限复跑 46h 的 42 组，再重测单槽和 FFT，重建并校验全部 14 套回执。复核归档保留第一次的末行、完整日志摘要和 42 组名称，原始含本地绝对路径的日志留在工作目录。

## 首轮后另列的两项诊断

主测和 6 项复测后，counter 常驻请求两次变慢，编辑首条新进程回复的 P95 一次超线。追加一组独立诊断，不改第 74 阶段判据。依次固定 CPU 10 和 12，沿用同一输入、完整字节与同版参照。每窗重复 12 组三方 counter 常驻请求，另测 101 轮完整编辑和同版 101 轮。仍按原配对变化与波动比较 counter，首条回复沿用原 P95 与 MAD 复查线。保留两个窗口的所有样本。复测命令为 `python3 -m experiments.stage83legacy.extra "$new" "$rc1/dist/kit/xdl" "$rc2/dist/kit/xdl"`。

追加两窗的[压缩样本与摘要](diagnostics/)可用 `python3 -m experiments.stage83legacy.review` 重算。记录保留完整编辑输入、回复和原始时间，判读只针对预先选定的两项。主回归的[原始样本](rc2/)独立保留。
