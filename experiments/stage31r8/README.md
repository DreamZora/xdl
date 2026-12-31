# 31b 事前判据 · R8 的声明式镜像

基线 `0c6e7f3`，本地默认程序 SHA-256 为 `5315edc05682046c7e0fa53432965024610356db9756113dd5bdf9e88c9e3bdb`。复用 [26 阶段的包生成器](../stage26cpu/workspace.py)和[完整轨迹摘要](../stage26cpu/results.json)。历史源、固件、测量只读，每次在空目录生成。

- 先检查旧版工程构建在缺少镜像时如何失败。改进后只在 machine 包声明 CODE 和 DATA，由根包继承。pipeline 不用镜像。检查工程解析、完整构建、单包构建和锁，逐项核对相对路径及内容摘要，所有测试文件、锁和镜像都要能离开原目录使用。
- 原固件的 off 和 handoff 各 24,001 次引脚观测及 256 次存储扫描。脏行程序另有 8 组各 1,856 个事件。总计 63,362 个事件，保留显式双时钟电平和输入顺序。先从独立于工程构建的解释器结果检查历史摘要和指令、内存、总线、UART 或脏行保持边界，再用完整期望走工程事件入口。模型、原档与重放三者都要一致，缓存命中不重复计作执行。
- 单独改动 CODE、DATA、删除镜像或故意给错内容。固定锁下拒绝差异，主动改锁的失败不得覆盖原锁。只换固件，保持源码、路径、参数和另一份镜像不动，核对实际可观察内容与首次差异，恢复后重放。若缓存可用，验证流水核可独立复用且机器包、顶层不误命中。
- 本轮只验本地工程与解释器。以实际执行结果区分按工程调用、独立重放与未覆盖项。未做综合和上板，不推断器件初始化保证。

## 从仓库根复测

需要 Python 3.11+、Git 历史和默认 Rust 编译器。使用项目内已有的两份固件与第 26 阶段存档，不调用汇编器。输出位置须为新路径。保留工程约需 150 MiB。去掉 `--out` 和它的参数可在临时目录运行，用完自动清理。

```sh
set -eu
mkdir -p target
work=$(mktemp -d "$PWD/target/review31.XXXXXXXX")
cargo build --locked --release --bin xumi
exe="$PWD/target/release/xumi"
python3 -m experiments.stage31r8 --compiler "$exe" --compare \
  --save "$work/check.json" --out "$work/layouts"
python3 -m unittest discover -s experiments/stage31r8 -t .
python3 -m xumi_tools.project "$work/layouts/original/off.toml" \
  --compiler "$exe" --locked --events
```

`--compare` 比较所有配置、轨迹、锁、产物与故障，只允许编译器文件指纹不同。直接操作保留工程时，原固件在 `original`，脏行程序在 `dirty`。两个目录都有 `off.toml` 与 `handoff.toml`。另在 `original/switch.toml` 做纯镜像切换，结束时恢复原固件、扫描测试和锁。脚本在两种缓存设置下分别验证固件切换，要求可选复用入口也可用。

旧 Python 工具的失败可在同一终端继续复现。初次实测的 Rust 文件与本阶段验收文件相同，只换工程工具。

```sh
mkdir "$work/legacy"
git archive 0c6e7f3 xumi_tools | tar -x -C "$work/legacy"
python3 -m experiments.stage31r8.legacy --tools "$work/legacy" --compiler "$exe" > "$work/old.json"
cmp experiments/stage31r8/legacy.json "$work/old.json"
```
