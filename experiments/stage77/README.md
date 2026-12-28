# 从固定修订运行分层验收

只复核已提交的 [1.0.0-rc.1 联合记录](rc1/unified.json)时，在仓库根运行 `python3 -m unittest discover -s experiments/stage77 -t .`。这一步从各阶段归档还原 18 份报告，检查程序身份、必测分组、编辑样本与物料摘要，并验证残缺长测或换错样本会被拒绝。它无需构建目录，也不会重建程序或执行硬件仿真。

从仓库根运行。使用包含完整历史的克隆，安装 Rust 1.99、Python 3.14、bubblewrap、readelf、LLVM 21、Icarus、Yosys、OpenSTA、SG13G2 三角及两种 FPGA 的配套工具。按 [71](../../docs/stage-71.md) 准备 XDL_UPDATED_YOSYS，按 [69](../../docs/stage-69.md) 设置 XDL_LIBERTY，按 [72 FPGA](../../docs/stage-72fpga.md) 设置 XDL_ECP_ROOT，显式传入 LLVM_CONFIG。需要可信项目、工具链和包。外部工具缺失时该层失败。

```sh
set -eu
work=$(mktemp -d)
run=experiments/stage77/check.sh
sh "$run" build "$work/one" "$rev"
sh "$run" build "$work/two" "$rev"
sh "$run" quick "$work/two"
sh "$run" systems "$work/one"
sh "$run" device "$work/one"
python3 -m experiments.stage77 "$work/one" --replica "$work/two"
```

`rev` 为要交付的完整提交号。脚本使用新目录，各层可分别重建。quick 检查包、故障、库和三个短测。systems 验证语言、MCU、计算阵列和规模。device 复测时序、写入和 FPGA 整机。各组可并行执行，保留相同程序、参数和输出路径。汇总器检查已成功执行的报告是否同版、齐全且非短测，不替代各程序的行为断言。用公开交付记录的外部摘要核对包来源，不要把同目录内的摘要当作信任依据。

跨文件系统时，原 `git clone --local` 在向 `/tmp` 建立硬链接时报告 `Invalid cross-device link`。构建和矩阵入口现均加 `--no-hardlinks` 复制对象，已在第二个文件系统用两种克隆方式各复核一次归档。完整构建要为多份 Cargo 目录预留空间，可用 `TMPDIR` 选择工作盘。

另用 `sh "$run" matrix "$work/full" "$rev"` 独立完成全仓六配置测试、Clippy、长测、别名和 Python 全集。参照[第 73 阶段](../../docs/stage-73.md)和[迁移步骤](../../docs/stage-76.md)分别核对编辑与升级。候选还需对照预览版的性能、库合同和故障。只有实际重建、复核通过的项目才列入放行记录。

### 全新目录的标准库检查

冻结的 rc.1 包中 START.md 末段可选的 Python 命令默认读取开发树的 `target/release/xdl`。使用未构建的干净源码时，在仓库根运行 `python3 -m xdl_tools catalog check --std --compiler "$work/one/dist/kit/xdl"`。quick 现在显式传入包内程序，避免误用开发树程序。纯 XDL 的快速上手不依赖这个工具。

## 复核 1.0.0-rc.1

此节仅复现冻结的 RC1。[第 78 阶段](../stage78mask/README.md)已修改 XMaskMerge。重跑 75 时请在 `67380794` 的干净副本中执行并传入绝对路径。该修订包含候选的原库与完整验收工具。第 77 阶段脚本已为 75 自动检出该副本，继续按包内源码逐文件核对。修正后的行为与成本单独复测。

先用上述 build 命令在 `"$work/preview"` 生成 `508d14f1`。然后以 `ef9672ee` 为 `rev` 执行本页两次候选构建、quick、systems 和 device。用当前验收脚本对照早期交付，保留目录下的 tree、dist、default 和 jit。建议等待其他负载退出后再跑容量和硬件复测。下方脚本另建配置矩阵，串行执行各层，可根据本机的物理核指定 MAP_CPU、REPLAY_CPUS 与 EDIT_CPU。性能试验和日常反馈不要与全仓并行构建混测。

```sh
sh experiments/stage77/check-candidate.sh "$work/preview" "$work/one" "$work/two" "$work/matrix"
python3 -m experiments.stage77.rc "$work/one" "$work/two" "$work/preview" "$work/matrix/results.json"
```

每条命令都要求前序成功。单独复测见 [编辑](../../docs/stage-73.md)、[性能](../../docs/stage-74.md)、[库](../../docs/stage-75.md)、[迁移](../../docs/stage-76.md)和[构建矩阵](../stage77matrix/README.md)。汇总按 program、commit、锁和摘要交叉核对实际运行的记录。故障首差、性能异常的复查和单项是否兼容仍需查阅相应报告。补充测试不会覆盖第一次失败。
