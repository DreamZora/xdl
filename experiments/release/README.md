# XDL 1.0.0 发行复核

正式源码和验收记录各有固定身份。归档中的 `release.json`、[构建收据](build.json)和标签 `legacy_v1.0.0` 指向同一份源码。验收脚本和后续报告在主分支。复核要保留包含该修订的完整 Git 历史。使用 Python 3.14，在仓库根运行。GitHub 发布已撤下，复核时使用已保存的四个原附件或按下文重建。解压或运行前，先与独立取得的可信记录核对。

```sh
python3 -m experiments.release | cmp - experiments/release/verification.json
python3 -m experiments.release --verify-assets /path/to/archived-assets
```

第一条命令重算已归档的工程、语言、设备、库、迁移、配置和性能证据，与[发行摘要](verification.json)逐字节核对。第二条命令还核验保存的两份归档、校验表与验收摘要，不执行归档内的程序。重放性能只用于观察，不能以单个比率取代正确性或逐项回归检查。

[校验表](SHA256SUMS)包含两份归档和 `verification.json`。正式交付只使用这三个文件与校验表本身。首次超时和重试保留独立记录。附加性能诊断单列，未改变事先约定的比较顺序或替代首次结果。

## 从固定修订重建

在 [RC2 构建环境](../../docs/stage-83build.md)准备 Linux x86-64、Rust 1.99.0、GNU 工具链、Python、LLVM 21、隔离设施和离线 Cargo 缓存。下文使用 Bash，指定的工作目录须是新目录。两个副本均从 Git 取出跟踪文件，静态程序不依赖 Python、LLVM 或器件库。另建普通版和 ORC 版做对照。

```sh
set -eu
unset XDL XDL_COMPILER XDL_EDITOR_COMPILER CARGO_TARGET_DIR
export CARGO_NET_OFFLINE=true
rev=$(python3 -c 'import json; print(json.load(open("experiments/release/build.json"))["package"]["commit"])')
work=$(mktemp -d)/rebuild-1.0
mkdir "$work"
launcher=$PWD/experiments/stage83systems/matrix.sh
for slot in one two
do
    sh experiments/stage77/check.sh build "$work/$slot" "$rev"
done
python3 -m experiments.release.build "$work" "$rev" | cmp - experiments/release/build.json
(
    cd "$work/two/tree"
    sh "$launcher" "$work/one/dist" "$work/matrix"
)
```

核验两条构建路径、独立的内包回执、实际安装树和四种程序替换错误。六配置矩阵从干净副本另建普通版、兼容版、两种转发、ORC 与组合版，跑全部测试、默认忽略的十项和 Clippy。安装后另跑全部 Python 模块。用 `python3 -m experiments.release.acceptance --matrix "$work/matrix/results.json"` 对照本次核心记录和重建结果。配置测试脚本的工作目录和编译器路径不可共用。

首次在工程包仍写入时并发启动矩阵，安装侧的 `cp` 报告 `one/dist/kit/xdl: No such file or directory`，未运行任何安装侧测试。包完成后在原干净安装检出中按同一命令重新复制、运行六组 Python、比对文件并检查工作区。源码与别名侧独立执行。以三路日志共同核验为准，首次调度失败不计入通过。上面的入口已加提前检查，缺程序、包或报告时在创建工作目录前退出。冻结源码及其测试仍从原检出运行。

## 功能、性能与配套材料

- [语言与诊断](../../docs/1.0-language.md)另用[语言验收](../../docs/stage-71.md)里的两版 Yosys 环境，向 `experiments.stage71` 传入 `one/dist/kit/xdl`、`one/jit/release/xdl` 和 `one/f45.json`。对照原四轮编辑、69 时序、70 同址与多块转发。准备好原预览和 RC2 的安装目录后，执行 [核心复验脚本](recheck.sh) `sh experiments/release/recheck.sh "$work" "$preview" "$rc2"`，其中 `$preview` 和 `$rc2` 均为含 `dist/` 的目录。
- [标准库](../../docs/1.0-stdlib.md)、[大型工程](../release_systems/README.md)、[迁移](../release_migration/README.md)和[工程工具与时序](../../docs/1.0-tools.md)分别核对来源与可观察行为。
- [性能](../release_perf/README.md)单独留出窗口，勿与构建、综合或布线并行。保留同一开发版本的独立进程，不把微小差异归因于单项优化。
- [配套材料](../release_bom/README.md)对两个安装目录分别生成 `materials` 和 `materials-two`，核对重链接和原始声明。新建附件目录用 `python3 -m experiments.release --stage "$work" "$work/assets"`。此命令只准备和检查本地文件。
