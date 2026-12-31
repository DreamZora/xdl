# 复测不覆盖历史证据

从仓库根运行，需要完整 Git 历史和 Python 3.10+。在修改开始前记下 `base`，检查分支时用分叉点或合入前明确记录的提交。

```sh
base=$(git rev-parse HEAD)
# 修改、复测、按项提交后，仍使用同一个 base
python3 -m experiments.evidence_guard "$base"
python3 -m unittest discover -s experiments/evidence_guard -t .
```

检查范围为 `base..HEAD` 的每份提交相对各父提交的变化、暂存区和工作区相对 HEAD 的变化。改写、删除、改名和替换类型都会报告来源与路径；先覆盖再还原也会报告两次。新增文件允许进入历史。退出码 0 表示未发现覆盖，1 表示存在覆盖，2 表示基线或检查环境不正确。不要用已包含本次改动的提交作为基线。

## 为复测另存一份

**新归档统一放在 `experiments/<实验>/evidence/<本次运行>/`。** 这个子树按路径保护所有文件，包括非标准名的报告、原始观测、锁、日志和说明。先在新目录完成验收，再将确认要保留的文件一起提交。只在本地调试时，用仓库外临时目录或 `target/`。

例如重新计算第四轮修复题的题目摘要，原始 [frozen.json](../round4/repair/frozen.json) 仍作为独立判据：

```sh
base=$(git rev-parse HEAD)
dir=experiments/round4/repair/evidence
mkdir -p "$dir"
run=$(mktemp -d "$dir/repair.XXXXXXXX")
printf '%s\n' "$base" > "$run/revision.txt"
python3 -m experiments.round4.repair.freeze --json "$run/frozen.json"
python3 -m experiments.round4.repair.freeze
python3 -m experiments.evidence_guard "$base"
```

历史核对要从原修订读取原始输入；当前编译器的验收另跑、另存。需要记录实际编译器、扩展、外部工具和输入版本时，将各自来源与本次结果一同保存。写入端用[独占创建](../evidence_output.py)拒绝同名文件。本检查负责发现变更，不拦截文件系统写入，也不验证数值正确性。

## 已有归档的边界

- `docs/measurements/` 保护原始数据，图表 SVG 和说明 Markdown 可迭代。
- `experiments/` 保护既有归档目录、结果与观测文件。历史别名和特定目录见[路径规则](./__init__.py)。例如 `results.json`、`rc.json`、`samples.csv`、压缩报告和封存的作答源码都受保护。任意新文件名放在 `evidence/` 外不一定会被识别。
- 保护第 69、101 阶段的四份扩展锁，包括[原版 RAM 锁](../stage101/devices/ram-1.1.0.lock)；它们与日常工程的 `xdl.lock` 及可编辑例程、激励和接线配置用途不同。

在 `a52a4322`，这些规则覆盖 2,392 份实验文件和 430 份测量文件。回查到该提交为止的 JSON、JSONL、CSV、TSV、压缩文件及日志修改，识别出 113 条证据路径上的 137 次改写，另 13 条为工作输入或配置。这里按 Git 的 M 状态计数，不将一次改写直接等同于一次行为回归。例如 `8dbafe5a` 改写了 54ram、60ram、64ram、66、70soft 的五份结果，均能检出；追查依赖关系见[读端审计](../evidence_audit/)。
