# 首次接触与首差

按提交顺序复核，以下命令在仓库根执行。完整输入和首差由 `11bfb5d` 固定，来源、标签、外源别名、尾槽与掩码预期未改。

1. `python3 -m experiments.round3.allocator.migrate` 首次结果见 `7b5c310` 的 [first.json](first.json)。`Plan("Allocator.xdl")` 触发 `KeyError`，整组 `Group((4, 3), "chain")` 触发 `ValueError`。传 2 能生成两个等长的 3×8 位 RAM，不能满足 4×4 和 3×4 的要求。按预登记记两项整组不适用，未变更候选。单独迁移已有选择、布局和拼接工具通过，逐字节还原。E 的估算和逐位观测第一次即与预期相符。
2. 首次 `python3 -m experiments.round3.allocator --quick --orc target/8b-orc/release/xdl` 停在试验驱动的错误消息断言。驱动沿用了旧样本的 `E_TARGET: LLVM ORC does not support memory cells`，实际报告 `Allocator.xdl:12:13: E_TARGET: LLVM ORC does not support memory notes_a. Use the interpreter (end column 20)`。末词随真实存储名变化。改为严格检查本题文件、行列和存储名。首轮中止不计故障命中。改后同命令通过。ORC 按预期拒绝存储，不计仿真成功。
3. 首次全量 `python3 -m experiments.round3.allocator --orc target/8b-orc/release/xdl --json target/allocator-run1.json` 一次通过。[原始归档](results.json)保留全部四路、故障、普通和逐位观测、编译器摘要与工具版本。硬件 7 份源码 × 4 种格式 × 综合前后，56 次重放只用同一条独立轨迹。基线正常，所有六个源码故障均在预登记的引脚与采样点出现预期位串。普通观测第 3 拍漏掉来源错接，第 6 拍才发现，少写一位始终漏掉。
