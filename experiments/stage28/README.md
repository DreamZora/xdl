# 第 28 阶段合并复测

[联合验收](__main__.py)从 `0c6e7f33` 取第 20～26 阶段的八份基准；前六份沿用[第 19 阶段](../stage19/README.md)的固定判据。待验的十四份报告都从本次工作目录读取。

需要 Git 历史、Rust、Python 3.12+、Icarus、Yosys 和可选引擎所用的 LLVM 21。硬件对照以 Icarus 12.0 和 Yosys 0.52 的版本与输出为准。下面的路径都从仓库根执行。先做[四种构建](../stage18/README.md#隔离构建)并按[第 19 阶段](../stage19/README.md)生成 `$work/current` 下的六份报告。保留变量 `work`、`exe`、`jit`、`typed`、`both`。保留旧的 `old` 指向 `f3d6050`，另建本轮基线 `fe1fd44`。

```sh
set -eu
mkdir "$work/old19"
git archive fe1fd44 Cargo.toml Cargo.lock src build.rs examples | tar -x -C "$work/old19"
cargo build --manifest-path "$work/old19/Cargo.toml" --release --locked --bin xumi --target-dir "$work/base19"
previous="$work/base19/release/xumi"
python3 -m experiments.stage20a --old "$previous" --native "$exe" --full --json "$work/20a.json"
python3 -m experiments.stage21 --compiler "$exe" --hardware --logical > "$work/21.json"
python3 -m experiments.stage22 --compiler "$exe" --orc "$jit" --json "$work/22.json"
python3 -m experiments.stage25 --baseline "$previous" --compiler "$exe" --json "$work/25.json"
python3 -m experiments.stage26cpu --baseline "$previous" --compiler "$exe" --save "$work/26full.json"
python3 -m experiments.stage26cpu.workspace --compiler "$exe" --archive "$work/26full.json" --save "$work/26pkg.json"
python3 -m experiments.stage26dsp --baseline "$previous" --compiler "$exe" --json "$work/26dsp.json"
python3 -m experiments.stage26npu.relocate --compiler "$exe" --out "$work/relocate"
cp "$work/relocate/relocate.json" "$work/26npu.json"
python3 -m experiments.stage28 "$work" --old "$previous" --default "$exe" --types "$typed" --orc "$jit" --both "$both"
python3 -m unittest discover -s experiments/stage28 -t .
```

[核对程序](__main__.py)读取本次编译器文件计算摘要。原六份报告沿用字节级比较。新增八份只替换明确列举的二进制身份字段，解析 JSON 时拒绝重名键，统一键顺序与空白后逐字节核对。工具版本、硬件结果、样本、故障、资源计数及其余字段不放宽。[实测摘要](results.json)中 `stage19` 对应原文件，`integrated` 对应规范化后的内容。不同路径构建的编译器可能具有不同摘要。离线单测直接从归档计算，不会运行外部工具。

另跑以下检查。模型目录按[时序复测](../../docs/stage-15.md)准备，缺模型的跳过项不能计作 STA 验收。NPU 的搬移检查只复跑 Xumi 生成与来源映射，完整上游回接、模型调度与独立读响应见[独立命令](../stage26npu/README.md)。

```sh
export XUMI_COMPILER="$exe" XUMI="$exe" XUMI_EDITOR_COMPILER="$exe"
python3 -m experiments.stage23.summary
python3 -m experiments.stage23timing.library --compiler "$exe"
XUMI_LIBERTY="$libs" python3 -m unittest discover -s experiments/stage24 -t .
python3 -m experiments.stage26npu.verify
python3 -m experiments.stage27 --compiler "$exe" --verify
python3 -m experiments.stage18 --out "$work/xumi.tar.gz"
```

[交付记录](../../docs/stage-28.md)分开列出实际运行的版本、限制和未完成项。
