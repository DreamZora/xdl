# 42b　显式选择工程输出与器件证据

## 事前约定

沿用 [39b 的同步读口](../stage39b/shared.py)，深度 8、256，16 位掩码写、同步读新值与下游采样。按 [39cost](../stage39cost/README.md) 选默认 SV、默认字级、手写旁路 SV、实验 SV、实验字级。用原镜像和首字改为 0000 的镜像。每种均在 HX1K 与 ECP5 上核对，至少 40 组。原始块 RAM 缺模型时，将显式禁用块 RAM 的替代配置另列，不能悄悄换用。

- 工程使用现有 `xumi.toml`、目标包、镜像、测试、锁和 `xumi_tools.project` 内容缓存。每次显式选择工具链，按实际程序、源码、镜像与输出字节的摘要关联独立复测的资源和路径证据。保留报告与工具身份、目标原语模型、放置、RAM、逻辑、寄存器和下游 16 个端点的延迟。缺模型、超容量、未约束各自给出原因。没有对应证据时拒绝借用其他配置。选择由工程决定。
- 对每个深度与镜像独立计算读口和下游输出。冷构建与已有缓存均须通过完整轨迹，复用时另查缓存的轨迹摘要，所选 SV 或字级网表均由实际程序导出，与器件测量逐字节对应。以同一缓存先后切目标、输出格式、编译器开关、手写源与镜像并切回，逐项对照无缓存构建的产物、测试、选择和锁。另查过期锁、替换缓存、错误程序、相邻镜像或输出和缺测端点。拒绝结果不能发布错误工程。
- 每个深度、写法、目标和镜像交错比较冷构建与热缓存。固定一个逻辑核，正式 20 轮，两种先后次数相同。计时从写入工程输入到完成编译或内容复用、完整轨迹核对、所选输出生成、证据连接与落盘。另列命中状态、原始记录、中位数和尾部。预先计算两种镜像的独立预期。已测的物理映射与布线不计入编辑反馈。热缓存复用核过的轨迹，不把它算作重跑解释器的速率。本机测量不能决定默认策略。

## 生成一个带锁工程

[结论和成本](../../docs/stage-42b.md)与[器件重建](../../docs/stage-42paths.md)分开报告。从仓库根运行，使用 Python 3.11+。离线检查只需要仓库内的文件。

```sh
python3 -m unittest discover -s experiments/stage42b -t .
```

实际生成时，程序必须与这次指定的器件证据相符。先按[目标侧复跑](../stage42paths/README.md#复跑)准备实际测量与三份编译器，沿用其 `base` 变量。若程序与本仓库的归档完全一致，可改用 `evidence=experiments/stage42paths/results.json`。三份程序默认位置依次是 `target/release/xumi`、`target/forward/release/xumi`、`target/word/release/xumi`。

```sh
set -eu
evidence="$base/build/results.json"
out=$(mktemp -d target/select42.XXXXXXXX)
python3 -m experiments.stage42b --depth 256 --target hx1k --variant forward_il \
    --image edited --evidence "$evidence" --out "$out/new" --cache "$out/cache"
python3 -m experiments.stage42b --depth 256 --target hx1k --variant forward_il \
    --image edited --evidence "$evidence" --check "$out/new"
```

- `--depth` 取 8、256。`--image` 取 `original` 或 `edited`，默认原始镜像。`--variant` 取 `default_sv`、`default_il`、`manual_sv`、`forward_sv` 或 `forward_il`。第一组的两个默认入口和手写旁路使用默认程序。后两项各自使用双 RTL 或字级试验程序。可用 `--compiler` 显式指定一个实际程序。
- `--target` 取 `hx1k`、`ecp5` 或 `ecp5_nobram`。最后一项仅有 256 字的手写或两种试验的对应实测，须显式选择。退出 0 表示项目与目标都通过，退出 1 表示项目通过但所选器件缺模型或超容量，均保留诊断与实际产物。没有对应证据、选择不符、缓存错误或文件不符时退出 2。
- `--out` 使用新目录。按源、镜像、测试、目标、程序和工具配置构建，写出清单、目标包、锁、`measurement.json`、`selection.json` 和所选的 `ram.sv` 或 `ram.il`。受控的本地缓存可选。`--check` 不使用缓存，在空目录重建，检查给定目录的文件集合和全部字节，不能向其中添加日志等额外文件。这是固定工作负载上的工程实验，不接受任意外部工程。

## 检查切换和计时

沿用上方变量。若使用自定义程序，将 `--default`、`--forward`、`--word` 分别指向实际程序。合并验证只需第一条。计时使用 Linux 和可调度的单核，可按机器调整逻辑核号。输出目录须不存在。

```sh
python3 -m experiments.stage42b.measure --evidence "$evidence" --out "$out/replay" --verify-only
taskset -c 12 python3 -m experiments.stage42b.measure --evidence "$evidence" --out "$out/measure"
```

`checks.json` 记录 46 套锁、键、轨迹、目录摘要、106 次切换及错误，`delivery.json` 记录两种错换网表。计时另存 `samples.csv` 和 `report.json`，各行的 cold 与 hot 均按纳秒统计。使用新程序时检查重建后的真实身份，不能拿新程序套用旧器件结果。时长不要求逐字节一致。
