# iCE40 与 GateMate 的无板卡独立对照

此检查使用 GitHub Actions 的 Ubuntu 26.04 x86-64 主机。以 `2006bbf6` 的[阶段判据](../../docs/roadmap.md#第-173-至-183-阶段的共同验收)为基线。先独立核对工具与模型，再核对本次构建的 `xumi` 调用目标包的实际结果。主机脚本只负责构建工具、组织实验与独立判定，不参与交付程序的运行。

**外部工具生成的实现一律标为 `external_only`。** 按[追加判据](../../experiments/through183/README.md#原生位流追加登记)，原生生产只能由单个 `xumi` 在无 EDA、无脚本、无预生成实现的环境读取设计和器件数据。验证者可在独立步骤读取它生成的位流。两条路径的证据分别判断；外部综合、布局布线和打包得到的位流不能充当原生结果。工具环境的 `scope.json` 只标注外部对照和板级范围，不宣告任何阶段通过。

## 冻结的工具和判据

- **共用。** [Ubuntu 26.04](https://packages.ubuntu.com/resolute/) 的 Yosys 与 yosys-abc 0.52-2、Icarus 12.0-3。显式核对实际工具路径、芯片数据库、模型与修订。Python 可以在准备第三方数据库或运行独立参考时使用，不得是 Xumi、原生布线或打包程序的依赖。
- **iCE40。** [nextpnr 0.9](https://github.com/YosysHQ/nextpnr/tree/9715a1d56580d0652b4a90d58eb4096ba537e3ce) 关闭 Python，使用 Ubuntu 的 0.9-3 芯片数据库和 IceStorm 20250207。按[原补丁](../../experiments/stage53db/README.md)和 [IceStorm 时序源](https://github.com/YosysHQ/icestorm/tree/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz)生成 UP5K 组合 DSP 弧。数据库或原始模型不匹配时拒绝，不能以别的器件代替。
- **GateMate。** [nextpnr Himbaechel](https://github.com/YosysHQ/nextpnr/tree/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate) 配 [Peppercorn](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)，使用 CCGM1A1 数据库、原生 gmpack 与 gmunpack。路由后模型由[上游测试工程](https://github.com/YosysHQ/prjpeppercorn-test-cases/tree/d803f0b5b5578d0452d0db894e43ee31fb01ffa0)提供，连同来源和许可一并保留。测工具链用单个上升沿寄存器：输入取 0、1、0，沿后输出同序，沿间翻转不得透传；独立核对映射模型，另输出布线网表、时序报告、SDF、配置文本、位流和反解文本。显式替换为不存在的芯片数据库应拒绝。该自检不代表新包、RAM 或位流行为已通过。

## 分开判断

- [第 135 阶段](../../experiments/stage135/README.md)：HX1K 与 HX8K 两组、种子 1 / 7 / 41，按原始独立预期复核映射、布线和回读后 2,089 个观察点。故意换错 RAM 初始化位须在第 175 拍拒绝，恢复后通过。布线连接来自 nextpnr，未从位流独立恢复全部互连。
- [第 154 阶段](../../experiments/stage154/README.md)：UP5K 查表乘积，同三个种子。两份数字模型分别检查 2,399 个观察点和 121 次写入，另核对 50 个 RAM 引脚、16 条 RAM 读弧与 204 条组合 DSP 弧。漏弧、错脚、错误凭据、黑盒必须被发现，恢复原件后重建。打包位流只计生成，不计独立反解。
- 新任务按 175、179 和 181 分开核对，不得用之前两组的结果或工具自检代替。缺少某一任务的入口、工具、数据、输出或必需判据时该项失败；保留第一次错误，不修改旧证据。两种器件的实物烧写、上电启动、电气行为均为 `not_run`，不以任何数字模型代签。

## 在 Actions 运行

在 CI 手动选 `validation=devices` 并行检查[三个新目标的公开输入](../../experiments/stage194/targets/README.md)和 [YADAN 数字接口](../../experiments/stage194/eg4/README.md)。两个作业不运行 TD，不连接板卡。保留同修订的 Linux 程序七天，供受控的同机对照使用。仅检查物理后端接口时用 `validation=pir`。

[Boardless FPGA cross-checks](../workflows/targets.yml) 只接受手动触发和其他工作流的显式调用。选定已审阅的分支和范围：

```sh
gh workflow run ci.yml --ref "$branch" -f validation=targets -f target_scope=all
out=$(mktemp -d)
gh run download "$run_id" --pattern 'boardless-*' --dir "$out"
echo "$out"
```

| CI 的 `target_scope` 或独立工作流的 `scope` | 实际执行 |
| --- | --- |
| `187` | 在旧包之外制备试用模式，在 [HX8K](../../experiments/stage187/ice/README.md) 与 [CCGM1A1](../../experiments/stage187/gm/README.md) 独立解码和核对物理位置。GateMate 的 `counter-197/` 对照计数器的树形与表内寄存模式，[`ram-197/`](../../experiments/stage197/quality/ram.md) 检查掩码存储和控制极性 |
| `192` | [单独替换放置算法](../../experiments/stage192/placement/README.md)的两窗完整交付对照。使用原数据包，不计外部工具 |
| `synthesis` | [双族技术映射计时](../../experiments/stage192/synthesis/README.md)，单独替换模式查询并核对真实网表和解码 |
| `queue` | [队列消融](../../experiments/stage192/queue/README.md)，核对同分次序、两算法的布局布线代价与独立镜像 |
| `workspace` | [寻路工作区消融](../../experiments/stage192/queue/README.md#独立测量寻路工作区)，对照使用距离桶的修订，量两种算法和双线程的实际峰值、等待与镜像 |
| `router` | [更换求解器及线程数](../../experiments/stage192/router/timing.md)，测完整交付和布局布线，另从各个种子的镜像回放 |
| `193` | [改真值与单比特存储初始化](../../experiments/stage193/README.md)，复核常驻、恢复、全量及回本次数 |
| `series` | [连续多文件改稿](../../experiments/stage193/series/README.md)逐稿与全量实现比对，独立恢复实际接线、改价和换角结果 |
| `195` | 在两族原包运行[闸机与告警整机](../../experiments/stage195/systems/README.md)，验证副作用、缺时序拒绝和恢复，再[按实例对照两次交付](../../experiments/stage195/compare/README.md)。HX8K 的[时钟入口与同沿偏斜预算](../../docs/stage-189-ice-global.md)见 `ice-global.json`。GateMate 的[双角传播时钟与 OpenSTA 对照](../../docs/stage-189-gm-systems.md)见 `gm-systems/` |
| `tools` | 两种工具链、上述 HX / UP5K 独立回放和 GateMate 寄存器自检 |
| `load-probe` | [复查两种输入块](../../experiments/stage197/load/README.md)的建图、入边索引和释放成本。只编译两个历史读包器，不测完整交付 |
| `load` | [GateMate 装载成本](../../experiments/stage197/load/README.md)，在原包和树形寄存包上分别复核 |
| `quality` | [GateMate 推荐工具链对照](../../experiments/stage197/quality/README.md)，两份套件与原生程序轮换，从双方输出镜像独立回放 |
| `reference` | [GateMate 外部参考计时](../../experiments/stage197/README.md)，单独运行两窗共 28 轮。只测仓库固定的工具链，不能用来判定原生实现或厂商胜负 |
| `186` | [四器件固定成本与 48 份物理实现](../../experiments/stage186/benchmark/README.md)，另测直接表与相对模板、[PIR 配置复查至镜像关闭](../../experiments/stage186/packed/README.md)。按族计时，不执行外部 EDA |
| `probe` | 两种工具链自检、iCE40 基线及 181 的两组独立工具探针。仅用于调试适配器 |
| `175` | iCE40 基线和 `bash experiments/stage175/check.sh "$XUMI" "$RUNNER_TEMP/evidence/stage175"` |
| `179` | `python3 -B -m experiments.stage179.hardware "$XUMI" "$RUNNER_TEMP/evidence/stage179"`，以 HX8K 对照类型化通路 |
| `181` | GateMate 自检和 `bash experiments/stage181/check.sh "$XUMI" "$RUNNER_TEMP/evidence/stage181"` |
| `all` | 175、179、181 的外部对照，两家并行。阶段结果分开，单项失败不算全轮通过 |
| `data` | 隔离制包、结构检查、缓存与上传。不构建 Xumi，不做物理设计 |
| `native` | 准备并检查同一套数据，分两家运行原生生产、独立解码和行为回放，不调用外部布局布线 |
| `183` | 仅在独立验收开题后显式选择，不含在 `all` 中。准备器件数据和完整外部对照环境，两家分别运行 `python3 -B -m experiments.stage183.physical "$XUMI" "$part" --out "$RUNNER_TEMP/evidence/stage183"`，`part` 为 `hx8k` 或 `ccgm1a1` |

只缓存由固定源修订构建的第三方程序和独立器件数据库。需要 Xumi 时每次从实际 Git 修订重新构建，不复用旧实现或结果。`boardless-器件族-运行次数` 附件记录 `revision`、Ubuntu 软件包版本、选用的工具和本次报告。失败也上传已有文件供核查；以对应步骤的退出状态为准。正式收录时按[证据归档](../../experiments/evidence_guard/README.md)写入新目录。

[准备器](install.sh)只用于一次性 CI 运行器。外部工具对照的 iCE40 任务使用 `XUMI_ICE_ROOT=/usr`、显式 `XUMI_PNR`，官方工具及模型在 `/usr/bin` 和 `/usr/share/yosys/ice40`。GateMate 在 `XUMI_GM_ROOT/bin` 使用 nextpnr-himbaechel、gmpack 和 gmunpack，数据库为 `$XUMI_GM_ROOT/share/nextpnr/himbaechel/gatemate/chipdb-CCGM1A1.bin`，上游模型和许可在同前缀下的 `cpesim.v` 与 `COPYING`。不向开发机安装这些依赖。

## 工具环境首次复测

[运行 53139460020](https://github.com/DreamZora/xumi/actions/runs/53139460020) 在 `ed8e2b44b1d30a15225fc13279f95a603bba344b8095a6144bd35af2a81e7007` 上选择 `probe`。本轮仅校验外部工具和独立对照：

- [iCE40](https://github.com/DreamZora/xumi/actions/runs/53139460020/job/164553672367)：HX1K / HX8K 三个种子和模型故障恢复均通过，错误初始化在第 175 拍沿后检出。UP5K 主域同域路径依次为 19,388、19,654、19,388 ps；种子 7 与 [154 的旧记录](../../docs/stage-154.md#真实器件数字模型) 20,197 ps 不同，两次均按当次实际报告及完整端点检查，不跨运行推断差异来源。
- [GateMate](https://github.com/DreamZora/xumi/actions/runs/53139460020/job/164553672643)：寄存器的三次采样和三次保持均通过，缺失数据库被拒绝。种子 1 下，计数器和掩码 RAM 的外部工具位流均逐字节往返；后者映射到一块 `CC_BRAM_20K`。此处没有验证两份位流反解后的行为。

## 原生镜像的数据与解码判据

按 `c4255d29` 的[器件数据合同](../../experiments/fabric/contract.md)在新工作目录执行，和 `external_only` 分开留证。制包器只读取锁定的芯片数据库和本族转换器源码。禁止挂入待测工程、测试向量、网表、预先布局、参考实现和位流。上游数据版本和转换器源码标识共同约束缓存，设备目录只允许普通的 `device.json` 和 `switches.bin` 文件。外层另附来源、第三方许可和下载完整性清单。

- **数据检查。** 逐份检查料号、封装、签名版本、资源非空、引脚及开关端点范围、配置位地址与变长记录边界；错封装与截断开关必须拒绝。只有整族通过才能形成可下载包。通过结构检查不表示布线可达或模型行为正确。
- **隔离生产。** 分别用单个 `xumi implement` 读取 HX1K-TQ144、HX8K-CT256、UP5K-SG48 和 CCGM1A1-FBGA324 的数据。生产进程不挂载第三方程序和源码，输出目录新建；保留本次电路、布局、原生位流及报告。逻辑变更或实际换脚应影响实现，撤回后恢复。
- **独立回读。** 外部检查器从实际原生镜像解码，以独立输入和期望核对行为。若仅核对文件往返、借用原布线图或有未测引脚，须明确标记，不能判为完整独立行为通过。报告保留宿主总等待及首错；板卡依然为 `not_run`。

## 下载和复核原生数据

当前已验证的[数据包与位流检查](https://github.com/DreamZora/xumi/actions/runs/53147965801)使用 `icestorm-20250207-xumi-2` 和 `peppercorn-1.15-worst_spd-composite-1`。可从该次运行取附件，或在目标源码修订上手动选择 `validation=targets`、`target_scope=data` 重新生成。请保留每个目录内配套的两份文件；早期制包实验没有开关文件身份或没有区分 RAM 写沿，不应用于当前设计。

`data`、`native`、`183` 按同一[离线制包入口](data.sh)生成或恢复数据。iCE40 锁定 Ubuntu 的 `fpga-icestorm-chipdb=0~20250207git7fbf8c0+dfsg1-1build1`，GateMate 锁定上表的 Peppercorn 修订。缓存键含转换器源码树和制包脚本版本。[独立检查器](check_data.py)对新制和缓存数据执行相同检查，按器件导出 `devices.jsonl`；制包与传输只需一次，使用方不需要 Python。

```sh
run_id=53147965801
out=$(mktemp -d)
gh run download "$run_id" --pattern 'device-data-*' --dir "$out"
for dir in "$out"/device-data-*; do
    (cd "$dir" && sha256sum --check --strict SHA256SUMS)
done
```

从对应附件选择 `hx1k-tq144`、`hx8k-ct256`、`up5k-sg48` 或 `ccgm1a1-fbga324` 子目录传给 `xumi implement --device-data`，保留顶层 `SOURCES` 和许可。数据包不会包含 Python、外部工具或工程输入。

[`native` 入口](native.sh)调用 `bash experiments/stage175/native/check.sh "$XUMI" "$DATA_ROOT" "$OUT"`，GateMate 将 175 换为 181。两族分别保留 `native.log`、`native.time`（含生产和独立验收的总墙钟秒、峰值 KiB、退出状态）及 `native/` 原始产物。必须逐个取得种子 1、7、41 的 `image.bit`、`circuit.json`、`layout.json` 和 `report.json`，且各阶段独立验收命令全部成功。第三方工具只供宿主核对；原生任务不构建或挂载 nextpnr。

## 首次隔离制包

[运行 53143111459](https://github.com/DreamZora/xumi/actions/runs/53143111459) 在 `6bae1e7263dbbeb8a6adba4fc7dce2143c08e75c10abd99a784bc1f2c05f52ef` 选择 `data`。两族均从锁定的数据库转换，完成结构检查、错封装和截断记录拒绝、传输完整性校验、缓存和上传。下表按各附件的 `devices.jsonl` 统计。开关是有向记录数，不能当作可同时启用的连接数。本轮不运行待测电路。

| 数据包 | 物理线 | 有向开关 | 配置位 |
| --- | ---: | ---: | ---: |
| [HX1K-TQ144](https://github.com/DreamZora/xumi/actions/runs/53143111459/job/164565147292) | 27,682 | 319,904 | 256,768 |
| [HX8K-CT256](https://github.com/DreamZora/xumi/actions/runs/53143111459/job/164565147292) | 135,174 | 1,652,480 | 1,079,808 |
| [UP5K-SG48](https://github.com/DreamZora/xumi/actions/runs/53143111459/job/164565147292) | 103,383 | 1,219,104 | 831,488 |
| [CCGM1A1-FBGA324](https://github.com/DreamZora/xumi/actions/runs/53143111459/job/164565148140) | 1,825,443 | 7,003,384 | 6,166,960 |
