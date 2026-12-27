# 合并版复测

先按[隔离构建](../stage18/README.md#隔离构建)准备 `work`、`old`、`exe`、`typed`、`jit`、`both` 六个变量。需要对应版本的 Python、LLVM、Yosys 与 Icarus。默认选当前工程。不要向这些命令加历史选项，旧版测量另用[第 18 阶段入口](../stage18/README.md#对照八份报告)。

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
