# 合并版复测

先按[隔离构建](../stage18/README.md#隔离构建)准备 `work`、`old`、`exe`、`typed`、`jit`、`both` 六个变量。需要对应版本的 Python、LLVM、Yosys 与 Icarus。此处的“当前”指第 19 阶段选用的六组工程。历史报告锁定在 `80f31b80`，五个用户库工程的试用组件对照取自 `8589ee5e` 的[修正版](../narrow_fix/current17.json)。候选由调用方指定，并从新目录 `$now` 复核结果。不要向这些命令加历史选项，旧版测量另用[第 18 阶段入口](../stage18/README.md#对照八份报告)。

```sh
now="$work/current"
mkdir "$now"
python3 -m experiments.import_usage --compiler "$exe" --orc "$jit" --json "$now/imports.json"
python3 -m experiments.ram_defined --compiler "$exe" --json "$now/ram.json"
python3 -m experiments.stage12c --baseline "$old" --compiler "$exe" --candidate "$typed" --orc "$both" --json "$now/stage12c.json"
python3 -m experiments.narrow_fix --compiler "$exe" --orc "$jit" --json "$now/narrow.json"
python3 -m experiments.stage13 --compiler "$exe" --orc "$jit" --json "$now/stage13.json"
python3 -m experiments.stage17 --compiler "$exe" --baseline experiments/stage17/baseline.json --json "$now/stage17.json" --jobs 4
python3 -m experiments.stage19 "$now" --default "$exe" --types "$typed" --orc "$jit" --both "$both"
python3 -m experiments.stage17.compatibility --baseline "$old" --compiler "$exe" --fft-cost
python3 -m experiments.stage17.compatibility --baseline "$old" --compiler "$exe" --fft-cost --historical
python3 -m unittest discover -s experiments/stage19 -t .
```

[核对程序](__main__.py)按阶段选择已经提交的独立报告，替换指定的编译器摘要后逐字节核对本次六份 JSON。工具版本、旧基线、源码摘要、刺激、引脚、状态和故障等其他字段都必须相符。[本次摘要](current.json)记录原始文件的 SHA-256。若工具版本不同，保留新报告并分析差异。最后的离线检查只核对归档及拒绝条件。

## 五个工程只传顶层

```sh
python3 -m experiments.stage19.projects --compiler "$exe" --json "$now/projects.json"
```

输出文件必须是新路径。[工程转换](projects.py)只用于这五组固定样本。在临时目录恢复阶段 17 的试用库改写，按预先给定的实例图生成一份用户库清单。顶层直接实例化的模块设为公开，其他模块保持私有。顶层导入这个库，子模块和试用库成员均在同一库内按短名解析。每次编译都只传顶层，完整文件集合另作校验。按独立预期检查实例图与故障位置，逐拍核对所有定义的引脚和综合前后回放。比较状态与通用单元数，允许实例类型名、来源、文件大小与摘要改变。这个转换仅适用于固定样本的书写格式，没有对用户文件做自动迁移。
