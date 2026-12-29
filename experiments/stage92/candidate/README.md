# 第 92 阶段的冻结库

用 `--library-root experiments/stage92/candidate` 单独选用。基于主分支 `601edc18` 的正式库，加入原实验根的舍入、掩码合并和统一使能延迟，保留每项的原接口、参数域、行为和逻辑键，另声明本轮重点复核的参数。原有文件来自 stdlib/std，候选来自 experiments/stdlib 下的 std/XRoundEven、trial/XMaskMerge 和 std/XDelay。声明的参数以外仅提醒。此快照用于首轮保留任务和独立修改。正式收录取决于验证结果。
