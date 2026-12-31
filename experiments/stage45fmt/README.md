# 45b　格式化与编辑器集成

## 事前判据

从 `bd5a2d6` 的[编辑器](../../xumi_tools/editor/)出发。已有 `editor fmt` 的标准输入、标准输出和 `--check`，已有 LSP 全文排版。实查没有文件写回选项，没有选区排版，`min -0.05ns` 会被排成 `min - 0.05ns`。词法仍保持符号与数值两个记号。

1. 保留已有只读命令与返回码。仅显式 `--write` 允许修改调用方指定的单个源文件。在任何写操作前用给定的 Rust 编译器检查原文和内存中的候选文本。支持用 `--project` 指定调用工程，核对逻辑导入、依赖、约束和初始化镜像，不改锁、脚本或其他成员。拒绝改写镜像、软硬链接、非普通文件、错误源和检查期间已被其他程序修改的文件。复跑幂等，写回保留权限及所有换行，失败不留下半行或临时文件。
2. 为 LSP 增加选区排版。按 UTF-16 位置检查端点，只覆盖选中行，半开区间恰好结束于下一行首时排除该行。保留整篇的嵌套缩进上下文及空格或制表符设置。错误输入、代理对中点、未打开文档及不可编辑的镜像均不生成错误编辑。限制由深层缩进生成过大的 LSP 文本。LSP 不保存文件。
3. 保留行内注释原文、路径引号内的内容、分词、换行样式和有无末尾换行。明确核对带符号的时序量、二元运算和 `+%`、`-%`、`+&`。用真实编译器复查多文件工程与逻辑库、时序约束和存储工程。比较去掉源码列后的 IR、关闭来源注释的双 RTL、直接网表及已有激励。范围限排版，不新增语言规则或推断电路行为。

## 从仓库根复测

使用 Python 3.11+、Rust release 和可信的本地源码。复测工具只在临时副本中写入文件。用 `--out 路径` 可另存本次报告。若编译器版本不同，`--compare` 单列程序摘要差异，源码、轨迹及产物结果仍须一致。

```sh
cargo build --release --locked --bin xumi
export XUMI_EDITOR_COMPILER=target/release/xumi
python3 -m unittest discover -s experiments/editor -t .
python3 -m unittest discover -s experiments/stage31editor -t .
python3 -m unittest discover -s experiments/stage45fmt -t .
python3 -m experiments.stage45fmt --compiler "$XUMI_EDITOR_COMPILER" --compare
```

[三项工程重建](__main__.py)与[离线复核](test_evidence.py)分别核对编译结果和原始轨迹。用法及边界见[排版与选区报告](../../docs/stage-45fmt.md)。
