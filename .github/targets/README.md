# iCE40 与 GateMate 的无板卡验收

此检查使用 GitHub Actions 的 Ubuntu 26.04 x86-64 主机。以 `2006bbf6` 的[阶段判据](../../docs/roadmap.md#第-173-至-183-阶段的共同验收)为基线。先独立核对工具与模型，再核对本次构建的 `xumi` 调用目标包的实际结果。主机脚本只负责构建工具、组织实验与独立判定，不参与交付程序的运行。

## 冻结的工具和判据

- **共用。** [Ubuntu 26.04](https://packages.ubuntu.com/resolute/) 的 Yosys 与 yosys-abc 0.52-2、Icarus 12.0-3。显式核对实际工具路径、芯片数据库、模型与修订。Python 可以在准备第三方数据库或运行独立参考时使用，不得是 Xumi、原生布线或打包程序的依赖。
- **iCE40。** [nextpnr 0.9](https://github.com/YosysHQ/nextpnr/tree/9715a1d56580d0652b4a90d58eb4096ba537e3ce) 关闭 Python，使用 Ubuntu 的 0.9-3 芯片数据库和 IceStorm 20250207。按[原补丁](../../experiments/stage53db/README.md)和 [IceStorm 时序源](https://github.com/YosysHQ/icestorm/tree/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz)生成 UP5K 组合 DSP 弧。数据库或原始模型不匹配时拒绝，不能以别的器件代替。
- **GateMate。** [nextpnr Himbaechel](https://github.com/YosysHQ/nextpnr/tree/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate) 配 [Peppercorn](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)，使用 CCGM1A1 数据库、原生 gmpack 与 gmunpack。路由后模型由[上游测试工程](https://github.com/YosysHQ/prjpeppercorn-test-cases/tree/d803f0b5b5578d0452d0db894e43ee31fb01ffa0)提供，连同来源和许可一并保留。测工具链用单个上升沿寄存器：输入取 0、1、0，沿后输出同序，沿间翻转不得透传；独立核对映射模型，另输出布线网表、时序报告、SDF、配置文本、位流和反解文本。显式替换为不存在的芯片数据库应拒绝。该自检不代表新包、RAM 或位流行为已通过。

## 分开判断

- [第 135 阶段](../../experiments/stage135/README.md)：HX1K 与 HX8K 两组、种子 1 / 7 / 41，按原始独立预期复核映射、布线和回读后 2,089 个观察点。故意换错 RAM 初始化位须在第 175 拍拒绝，恢复后通过。布线连接来自 nextpnr，未从位流独立恢复全部互连。
- [第 154 阶段](../../experiments/stage154/README.md)：UP5K 查表乘积，同三个种子。两份数字模型分别检查 2,399 个观察点和 121 次写入，另核对 50 个 RAM 引脚、16 条 RAM 读弧与 204 条组合 DSP 弧。漏弧、错脚、错误凭据、黑盒必须被发现，恢复原件后重建。打包位流只计生成，不计独立反解。
- 新任务按 175、179 和 181 分开核对，不得用之前两组的结果或工具自检代替。缺少某一任务的入口、工具、数据、输出或必需判据时该项失败；保留第一次错误，不修改旧证据。两种器件的实物烧写、上电启动、电气行为均为 `not_run`，不以任何数字模型代签。

## 在 Actions 运行

[Boardless FPGA checks](../workflows/targets.yml) 只接受手动触发和其他工作流的显式调用。选定已审阅的分支和范围：

```sh
gh workflow run targets.yml --ref "$branch" -f scope=all
out=$(mktemp -d)
gh run download "$run_id" --pattern 'boardless-*' --dir "$out"
echo "$out"
```

| scope | 实际执行 |
| --- | --- |
| `tools` | 两种工具链、上述 HX / UP5K 独立回放和 GateMate 寄存器自检 |
| `probe` | 两种工具链自检、iCE40 基线及 181 的两组独立工具探针。仅用于调试适配器 |
| `175` | iCE40 基线和 `bash experiments/stage175/check.sh "$XUMI" "$RUNNER_TEMP/evidence/stage175"` |
| `179` | `python3 -B -m experiments.stage179.hardware "$XUMI" "$RUNNER_TEMP/evidence/stage179"`，以 HX8K 对照类型化通路 |
| `181` | GateMate 自检和 `bash experiments/stage181/check.sh "$XUMI" "$RUNNER_TEMP/evidence/stage181"` |
| `all` | 175、179、181 两家并行。阶段结果分开，单项失败不算全轮通过 |
| `183` | 仅在独立验收开题后显式选择，不含在 `all` 中。两家分别运行 `python3 -B -m experiments.stage183.physical "$XUMI" "$part" --out "$RUNNER_TEMP/evidence/stage183"`，`part` 为 `hx8k` 或 `ccgm1a1` |

仅缓存由固定源修订构建的第三方程序和数据。Xumi 每次从实际 Git 修订重新构建，原始结果不复用。每个 `boardless-器件族-运行次数` 附件有 `revision`、Ubuntu 软件包版本、外部工具来源、运行依赖及本次生成的报告。失败也上传已有文件供核查；以对应步骤的退出状态为准。正式收录时按[证据归档](../../experiments/evidence_guard/README.md)写入新目录。

[准备器](install.sh)只用于一次性 CI 运行器。iCE40 任务使用 `XUMI_ICE_ROOT=/usr`、显式 `XUMI_PNR`，官方工具及模型在 `/usr/bin` 和 `/usr/share/yosys/ice40`。GateMate 在 `XUMI_GM_ROOT/bin` 使用 nextpnr-himbaechel、gmpack 和 gmunpack，数据库为 `$XUMI_GM_ROOT/share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin`，上游模型和许可在同前缀下的 `cpesim.v` 与 `COPYING`。不向开发机安装这些依赖。
