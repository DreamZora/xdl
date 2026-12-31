# 第 18 阶段　本地试用与交付验收

现行 Xumi 请用[本机验收包](../experiments/stage136delivery/README.md)。[第 51 阶段的静态试用包](stage-51.md#重建与试用)含三项默认语言特性和 14 组标准库。本文保留当时的实现与实测。后续进展见[源码库与试用包](stage-19.md)及[vvp 故障定位](vvp-fault.md)。旧结果按[历史选项](../experiments/stage18/README.md)复测。

**默认编译器可独立运行。** 本轮保留 Cargo 版本 0.6.0，未打稳定标签或发布外部分发包。Rust 源码截至 `37abe69`。默认语法保持不变，[局部类型](stage-12c.md)为编译时选项，[七个试用模块](../experiments/stdlib/README.md)仍通过 `--lib` 传入。配套工程工具从源码运行。所有反馈的结论与复核条件见[逐项结果](feedback-results.md)。

## 本地试用包

在历史修订 `a6ddfcf` 的仓库根运行。需已提交的 Git 源码、x86-64 Linux、Python 3.12+、Rust 与 Cargo、readelf 和可用的 Cargo 锁定依赖。输出必须是新文件。工作区未提交的修改不会进入试用包。

```sh
python3 -m experiments.stage18 --out target/xdl-trial.tar.gz
work=$(mktemp -d)
tar -xzf target/xdl-trial.tar.gz -C "$work"
(cd "$work" && ./xdl examples/blink/next.xdl -P CLK_HZ=6 --sim examples/blink/short.jsonl)
```

[构建与验收程序](../experiments/stage18/__main__.py)用 `git archive` 隔离输入，从锁文件构建默认特性集的静态 ELF。检查程序头无解释器、动态段无共享库依赖。解包到第二个临时目录，校验清单后清空进程环境。逐项验证 Blink 五拍、四种输出中的源名、V1 轨迹、去掉参数后的第 4 拍首差、七个试用模块的签名和组合示例十拍。另查默认版明确拒绝 ORC 与局部标注。包内附[调用示例](../experiments/stage18/QUICKSTART.md)。

在 `a6ddfcf` 从两个临时目录独立构建。两份压缩包均为 1,773,461 字节，逐字节相同。此后只增加复查证据、测试及文档。清单带 Git 完整修订，切换提交会改变包摘要。这次对照只覆盖本机同一工具链。

| 文件 | SHA-256 |
| --- | --- |
| 静态 xdl | `ac48624112d0e8b8573c4782db6728c8e0517d3ba5d67f24dc310518e9fd0c67` |
| 本地压缩包 | `9b7897b2dad86cd47ea4ffca4d2f87c42b8c2ec7547addb810d2e300849fd383` |

## 合并回归

本机 Linux x86-64、rustc 1.93.1、Python 3.14.4、LLVM 21.1.8、Icarus 12.0、Yosys 0.52、OpenSTA 2.0.17。使用 [SG13G2 三角库](stage-15.md)。默认 release、局部类型、ORC 和两者同时启用分别构建。各项对照使用[实际二进制摘要](../experiments/stage18/merged.json)，静态包单独计量。

| 项目 | 结果与解释 |
| --- | --- |
| Rust | 四种构建依次通过 299、302、318、321 项 `cargo test --locked --all-targets` 和 Clippy 严格检查。四种构建各有七项标为忽略。另在默认 release 提供存储夹具后显式执行这七项，全部通过。格式检查通过 |
| Python | 在干净克隆内枚举 382 个测试模块，分六组运行。共 1,523 项全部通过，无跳过，含外部工具和库。专用子进程显式安装中断处理器，解决非交互后台继承忽略 SIGINT 导致测试失效的问题 |
| 原兼容集 | [第五阶段](stage-5.md) 52 项通过。双 RTL 每种另跑 36 个配置、3,746 组向量、190 组嵌套样本及 38 项拼接宽度检查。[8c](stage-8c.md)完整回放 279,883 个正常事件、17 个预期拒绝和 4 个首差。第四轮 AI 原答案重放一致 |
| 工具与组件 | [12b](stage-12b.md)全部 25 个故障复核。[八份报告](../experiments/stage18/README.md)按指定字段核对本轮实际编译器摘要，其余数据与档案相同，含 12c 的 8 次未写高位差异。第 13 阶段重新执行 256 次硬件回放 |
| 工程与时序 | 清单锁定和编辑器命令可用。资源四路综合、空目录导出、实际三角分析通过。再次指向已有产物的目录被 `E_OUTPUT` 拒绝，在新目录复跑成功。时序检查仍保留违例和错角反例 |
| 大规模对照 | 合并后重验 16 套全程、88 套短测、89 套拒绝，1,007 套时序和 1,008 套超限。配对统计见[仿真](stage-16.md)和[时序](stage-16-timing.md)的隔离构建，合并短测只查兼容。冷恢复尾延迟未证明改善 |
| 系统重放 | N4a 轮询及 N4b 的四个配置通过解释器回归。对曾崩溃的 `irq_retry` 以 8 MiB 栈软限额重跑 [SV](../experiments/stage18/n4b.json)，综合前后各 10,746 拍。分组网表摘要前缀 `08cdc66497149b9f`，输入、测试台及资源与历史档案一致。[分段成本](../experiments/stage18/n4b-cost.json)单列。未复现 SIGSEGV，原因未明，未重跑所有 N4 硬件格式 |
| 原工程迁移 | 最终合并版再次复测[五个工程](stage-17.md)，原版和试用库改写每组九条路径、每条 16,883 拍，十个故障均命中。另验 60 份输出及 FFT 成本归因。R8 三配置、八次请求、[六种重启](stage-17-reset.md)、两份固件重建、四种格式综合前后 48 次回放通过。复位竞争仍能在刻意合并驱动时重现 |

## 兼容与复测

- [跨版本故障包](../experiments/stage18/bundles.py)在移除原文件后运行十次，六次重现原故障，四次预期拒绝。未添加字段的 Blink 首差包可双向使用。显式传 `stream_trace` 时，即便为 false，旧程序也不认识新键。将 `channel` 用作端口时，两版均报 `E_NAME`，改名建议改变诊断文字，交叉重放按完整诊断拒绝。保存原可执行文件或其构建修订。
- [长轨迹复测](stage-16-session.md)在最终合并版另跑七对，默认响应与旧版逐字节相同，先写数组时只有字段次序不同。[解释器 RSS 中位数](../experiments/stage18/check-interpreter.json)从 28,096 降至 12,848 KiB，[ORC](../experiments/stage18/check-orc.json)从 94,872 降至 79,376 KiB。不能由此推断持续交互延迟或所有工程的内存开销。
- 工程工具使用 Python 3.11+。从源码树运行 `python3 -m xumi_tools --help`，其中进程监督需 Linux 与 procfs。STA、综合、试验特性及 LLVM 各自使用独立依赖，未打入静态包。

[复测清单](../experiments/stage18/README.md)给出从 `f3d6050` 构建、四种新程序和八项对照的完整命令。测试可在干净仓库中按下列方式枚举。若没有指定实际工具和模型，检查跳过数。Rust 的额外七项另需按 [8b](stage-8b.md) 导出 `XUMI_STORAGE_DIR` 和 `XUMI_STORAGE_MCU` 对应的夹具。

```sh
cargo build --locked --release
cargo fmt --all -- --check
cargo test --locked --all-targets
cargo clippy --locked --all-targets -- -D warnings
export XUMI_COMPILER=target/release/xumi XUMI=target/release/xumi XUMI_EDITOR_COMPILER=target/release/xumi
export XUMI_LIBERTY="$libs"
git ls-files 'experiments/**/test*.py' | sed 's/\.py$//; s|/|.|g' | xargs python3 -m unittest
cargo test --locked --release --test expansion_limits --test storage_vectors --test storage_mcu \
  --test timing_scale --test hierarchy_perf -- --ignored --test-threads=1
```

## 仍需外部条件

按[路线图](roadmap.md)保留 R8 实板、10b 的 Vivado 真实路径和第四轮独立真人修改三项。未宣称器件签核、跨平台二进制兼容、正式语法扩展或稳定库 API。编译器不识别特定库名、工程协议或器件策略。后续新增证据沿用原反馈编号。
