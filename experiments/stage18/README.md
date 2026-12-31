# 本地交付复测

当前试用包和六种构建的入口见[第 51 阶段](../../docs/stage-51.md#重建与试用)。本页其余命令为第 18 阶段的历史对照。当前默认构建已启用局部类型，单独增加 `experimental-local-types` 不会改变默认行为。

在具有 Git 历史的干净检出目录运行。需 Linux x86-64、Python 3.12+、Rust、llvm-config-21、GNU time、Icarus 和 Yosys。归档比较会核对外部工具版本。版本见[验收报告](../../docs/stage-18.md)。回放可信的本地工程和归档。

## 隔离构建

```sh
set -eu
mkdir -p target
work=$(mktemp -d "$PWD/target/review.XXXXXXXX")
mkdir "$work/old" "$work/reports"
git archive f3d6050 Cargo.toml Cargo.lock src build.rs examples | tar -x -C "$work/old"
cargo build --manifest-path "$work/old/Cargo.toml" --locked --release --bin xdl --target-dir "$work/base"
export LLVM_CONFIG=llvm-config-21
cargo build --locked --release --target-dir "$work/default"
cargo build --locked --release --features llvm-orc --target-dir "$work/orc"
cargo build --locked --release --features experimental-local-types --target-dir "$work/types"
cargo build --locked --release --features llvm-orc,experimental-local-types --target-dir "$work/both"
old="$work/base/release/xdl"
exe="$work/default/release/xdl"
jit="$work/orc/release/xdl"
typed="$work/types/release/xdl"
both="$work/both/release/xdl"
out="$work/reports"
python3 -m experiments.stage18.bundles --baseline "$old" --compiler "$exe"
```

## 对照八份报告

[核验器](review.py)从 Git 修订 `f3b234a1` 读取八组历史判据。待验报告从命令指定的输出目录读取。这里固定使用 12c 的未初始化 RAM 和 13、17 的原版 XNarrow 复查历史数据。验收当前实现时去掉相应的历史选项，使用[当前 RAM 预期](../../docs/ram-defined.md)与[当前窄化成本](../../docs/narrow-fix.md)。

按原有归档逐字段检查，只将指定的编译器摘要换成本轮实际文件的摘要。旧编译器、工具和输入也需要匹配，改用其他构建时先检查差异。脚本不改写原始档案。[实测摘要](merged.json)保存了这次收到的完整文件 SHA-256。N4b 仅取历史崩溃涉及的那条路径，另存[原始输出](n4b.json)及[分段成本](n4b-cost.json)。双引擎长轨迹另见[复测说明](../session_trace/README.md)。

```sh
python3 -m experiments.range_checks --compiler "$exe" --json "$out/range_checks.json"
python3 -m experiments.stage12c --historical-unwritten --baseline "$old" --compiler "$exe" --candidate "$typed" --orc "$both" --json "$out/stage12c.json"
python3 -m experiments.stage12d --compiler "$exe" --hardware > "$out/stage12d.json"
python3 -m experiments.stage12e --compiler "$exe" --check --json "$out/stage12e.json"
python3 -m experiments.stage12f --compiler "$exe" --verify --json "$out/stage12f.json"
python3 -m experiments.stage13 --historical --compiler "$exe" --orc "$jit" --json "$out/stage13.json"
python3 -m experiments.reset_review --compiler "$exe" --compare experiments/reset_review/results.json --save "$out/reset_review.json"
(ulimit -S -s 8192 && python3 -m experiments.n4b.hardware --compiler "$exe" --profile irq_retry --target sv --json "$out/n4b.json" --cost "$work/cost.json")
python3 -m experiments.stage18.review "$out" --default "$exe" --types "$typed" --orc "$jit" --both "$both"
```

## 其他路径

```sh
python3 -m experiments.stage12b --compiler "$exe" --verify
python3 -m experiments.stage17.compatibility --historical --baseline "$old" --compiler "$exe" --fft-cost
python3 -m experiments.stage17 --historical --compiler "$exe" --baseline experiments/stage17/baseline.json --json "$work/stage17.json"
python3 -m experiments.stage18 --out "$work/xdl.tar.gz"
python3 -m unittest discover -s experiments/stage18 -t .
```

打包另需 readelf，只读取已提交的构建输入。试用包内含[最小调用说明](QUICKSTART.md)。单独调用打包命令无需基线、LLVM、EDA 工具或板卡。
