# 两套解包程序的物理实现复验

## 预登记 · 2027-01-01

实现起点 `f2976c1e`，本组入口起点 `066a4f58`。按[双构建合同](../../../docs/roadmap.md#每阶段如何保住正确性取舍与性能)在一台 GitHub Actions 运行器上用当前修订的普通版和静态 ORC 版分别交付。两份程序都从[各自验收包](../../stage136delivery/README.md)中解压。技能脚本在宿主机按解释器、ORC 两组核对；物理生产单独隔离，不挂载仓库、宿主脚本或外部 EDA。构建类型不改变硬件，只有技能仿真指定执行引擎。

| 公开输入 | 必须观察到的结果与反例 |
| --- | --- |
| [一字节声明](../../stage184/description/README.md)与[制包交接](../../stage184/pack/README.md) | 两种程序都能检查并编制；包内 6 根线、4 站、3 边、8 位，接收者只拿到对方的编制包。两种入口镜像异或、与、撤回异或为 `6e → 1e → 6e`；四行分别恢复。独立修改拼写、已编制图的一处索引、封装均须在发布前拒绝，恢复后同字节交付。非对称真值仅倒换表地址应由 `4e` 变为 `2e`。 |
| [时钟样例](../../stage189/README.md#单字节联合判据) | 镜像 `0f` 的每个使能位均影响行为。两角共十二个端点裕量与预登记逐项一致。只改倍频和输出分频令 VCO 降至 500 MHz；另删快角保持弧。前者即使未选档也拒绝，后者显式选档拒绝。恢复后原镜像与时序不变。 |
| [九档](../../stage185/hardware/README.md)和[帧](../../stage191/README.md) | 原 59 项与三个坏镜像，两种构建实际交付一致。按同一独立读回规则检查未用组员、101 字帧、地址、纠错、填充、校验与恢复；不得按输出长度单独签收。 |
| [四包 48 份](../../../docs/stage-186-bench.md) | **每套**从本次真实镜像恢复：iCE40 三款各 2 设计 × 3 种子，GateMate 2 设计 × 3 种子，另两族审计电路各 4 稿 × 3 种子。复用[原生回读](../../../.github/targets/README.md#下载和复核原生数据)与[审计稿](../../stage183/physical/native-plan.md)的独立解码、故障、恢复与图检查。两构建逐份核对镜像、布局、电路及报告。 |

[上游反例](../../../docs/studies/pir-regressions.md)中的声明漏用、索引错配、条件下降弧屏蔽上升沿、存储写沿及整帧省略，沿用上述公开判据。独立解码先取镜像与测试引脚，后对账生产图。错误、缺项、未测和恢复分列。公开回归不代替新保留题、真实器件完整时序签核、厂商速度或上板；两族实板均为 `not_run`。

## 在 Actions 运行

从已审阅的分支手动调用 [CI](../../../.github/workflows/ci.yml)，选择 `validation=physical-kits`。只在一次性的 Ubuntu 26.04 x86-64 运行器上执行。[配对作业](../../../.github/workflows/systems.yml)先解包并核对两套程序与库根。用本修订的技能脚本分别检查八组工程，再执行：

```sh
python3 -B -m experiments.through197.kits.models "$XUMI" "$JIT" "$OUT/physical/models"
bash experiments/through197/kits/images.sh ice40
bash experiments/through197/kits/images.sh gatemate
```

`XUMI`、`JIT` 是两套解包程序，`OUT` 是该次运行新建的证据目录，`physical` 为其中的新目录。两族分别制备[固定版本数据和独立工具](../../../.github/targets/README.md)，每个生产进程只装入本题所用的显式数据与输入。技能中的 HX1K 分频灯另做隔离生产，不计入 48 份。

下载 `paired-physical-kits-<运行次数>`，从 `revision.txt` 和两份 `kit-*.json` 确认实际程序。查看 `physical/` 下的结果：

- `models/{default,static-orc}/report.json`：按**接收者**记录交接镜像、必拒诊断、时钟和九档判定、帧故障。该组以两份报告和成功交付件一致为最终检查。
- `{ice40,gatemate}/paired.json`：各 30、18 份每套。先用[既有配对入口](../../through183/images.py)核对审计稿的旧回执，再用本次的每份镜像重新解码和回放。首次错配在第 5 拍检出。独立观测与生产图对账分列。
- 两族各自的 `{default,static-orc}/evidence/`：`native/多级路径` 下有交付和故障摘要，`timing.json` 保留旧包缺弧与未签核项。单项失败看对应步骤的首个异常与已上传材料；缺报告不能按通过处理。
