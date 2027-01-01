# 配置复查的两次分配

历史重放使用 `1e9861ac`（写标记）或 `a5daf42f`（另含分页）的同版工作流、实现和探针。当前的 `target_scope=186` 追加[紧凑配置对照](../packed/README.md)。旧分配诊断依赖两次具体的数组申请，不能直接用于新的内部表示。

## 预登记 · 2027-01-01

在 [53201740583](https://github.com/DreamZora/xumi/actions/runs/53201740583) 的 `12f46b5b` 上，CCGM1A1 单 LUT 的 18 次配置复查分为两簇：种子 1、41 的 12 次为 2.640～2.799 ms，种子 7 的 6 次为 0.148～0.159 ms。不只是少选了一条开关：同样两种电路在 [066a4f58](../benchmark/evidence/53171834273/gatemate/rows.jsonl) 都只要 0.132～0.208 ms。两轮不在同一台主机，不能相除判胜。

**待验假设。** 布线释放大块工作区后，配置生成的两个全片零数组（各 6,166,960 字节）可能碰到不同的空闲块。[glibc 的映射阈值](https://sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html)随程序的分配与释放变化，不能假设申请零数组就一定不写内存。跟踪每个数组的请求大小、耗时及 [minor faults](https://man7.org/linux/man-pages/man2/getrusage.2.html)，与固定映射阈值的同版副本比较。固定阈值影响整个进程，不能仅凭新旧耗时推断页归属，也不为产品设置分配器选项。

- 保留 [186 两窗](../../../docs/stage-186-bench.md)的原三臂、所有输入、计时点、产物对照和失败规则。另用相同输入、种子和未插桩的原探针，将候选与仅还原 `886fe7ae3b1f9ba6461f7eb28bc8c265e23ca308668a1f4e585f70c8373cbd0f:src/fabric/configure.rs` 的版本做单项消融。这份文件和观测到慢样本的版本一致。
- 消融只针对 CCGM1A1 单 LUT，首尾核各一窗、每窗 9 组三臂独立进程、种子 1/7/41 各 3 组。每组 A/R 是同一个对照探针的两份副本，B 是候选，以原始交付的布局和镜像逐字节复查。主项为 `configure_ns`，同时看 `configure_write_ns`，两窗分别超过 5% 和同版波动、分层重采样 95% 节省下界为正且 P95 不升方可判改善。观察分配的额外进程不计入筛查。
- [上游风险](../../../docs/studies/pir-regressions.md)：[FASM 的零值](https://fasm.readthedocs.io/en/latest/specification/line.html)不等于物理清零。核对默认一、显式低、高、同值重复与相反写入；第 63、64 位与最后一个非整字必须互不污染。两处冲突要按原请求顺序先报第一处，恢复后位图必须原样返回。保留[默认短路和反相](../../../tests/fabric_configuration.rs)、[同端点不同边](../../../tests/fabric_index.rs)及所有入边复查。
- 临时“已写入”表只需一位标记每个地址，不能与位值合并且忘记保留显式零。6,166,960 位的标记最多占 770,872 字节，65 位占 16 字节。即使分配器行为不稳定，也用可重复的工作区大小检查新旧实现；不把数组长度变化当成实际进程峰值变化。

## 在 GitHub Actions 复跑

手动 CI 选择 `validation=targets`、`target_scope=186`。[常规配对和表扫描](../benchmark/README.md)结束后，在同一 GateMate 任务内用 `bash experiments/stage186/recheck/run.sh "$RUNNER_TEMP/pir186"` 追加独立测量。需要 Linux glibc 的 [mallinfo2](https://man7.org/linux/man-pages/man3/mallinfo.3.html)。读取 `boardless-gatemate-1/recheck/`：

- `rows.jsonl` 是原探针的 54 次消融样本，`summary.json` 用[同一分层计算](../benchmark/summary.py)汇总。A/R 与 B 共用本次 CLI 的原件，不产生额外的 CLI 计数。
- `allocations.jsonl` 是另起进程的 24 次定位记录，不参与计时筛查。每窗每个种子都用两份实现分别跑默认设置与固定 128 KiB 阈值。仅在配置调用期间记录大于等于 512 KiB 的零分配：`bytes` 为申请字节，`ns` 为系统分配器调用时间，`faults` 是无磁盘 I/O 缺页次数的进程增量，`mmap_bytes` 为该次调用前后映射分配总大小的正增量。探针为单线程；数值不代表整台运行器或正式交付的峰值。

## 追加消融 · 按实际写入的导线分配占用记录

[第一次定位](../../../docs/stage-186-recheck.md)确认配置分配耗时与前序工作区有关，但没有指认哪个已释放的块。接着直接减少布线时触碰的对象。原整网和支路求解器在一次绑定时写满每根导线的 `Load`：CCGM1A1 有 1,825,443 根导线；单 LUT 只有四个导出单元，35 个开关。预期只读探索不应给空导线分配独立记录。不能改动支路快照、队列次序、物理端点或配置复查的先后顺序。

- 独立对照为空时、跨 63/64 边界、非整页最后一个地址。先读所有地址，再仅写其中三页，要求其余页共享空值，不增加独立页；同页重复写不能再分配。原始网络号 `usize::MAX` 与 0 不得截断或混同。移除临时反相标记后终端和其他页上的使用次数仍在。写满后按逐线数组核对全部字段。
- [上游局部回滚](../../../docs/studies/pir-regressions.md)的风险在于误释放其他支路。使用[现有重布测试](../../../tests/fabric_router.rs)覆盖共享、撤回、重试与支路多线程；复用[配置崩坏与恢复](../../../tests/fabric_configuration.rs)，分别在整网与支路回归中核对原开关身份。
- 两族在原 186 任务末尾各做单项消融。A/R 仅还原 `057a3677f440d4a3563f671aa7197a4612fabc7bb10aa17bd596bc7df9148699:src/fabric/pnr.rs`，B 原样，另有相同的 CLI 原件。各族固定 HX8K 的 `single_lut`、`workload` 或 CCGM1A1 的 `single_lut`、`masked_bank`，仍分两窗各九轮，三个种子轮换。每次用[原分段探针](../benchmark/fabric_measure.rs)重新放置、寻路，比较交付的布局与镜像。两族均需额外核实四器件 48 项原覆盖无交付差异。
- 主项是单 LUT 已建索引后的搜索 `indexed_route_ns`，另列 `pnr_ns` 及配置复查时间；同上两窗门槛。组内任一复杂设计的搜索或含索引时间两窗都增加超过 5% 和同版波动，不采用。单项消融不推算 CLI 峰值或等待，后者仍按 186 全程相对起点的独立结果判定。双峰是否消除另看固定种子在默认分配器下的实际记录。

同一 `target_scope=186` 在表扫描之后分别执行 `bash experiments/stage186/recheck/run.sh "$RUNNER_TEMP/pir186"`。两族的 `pages/rows.jsonl` 和 `pages/summary.json` 记录每个设计的原始数据和两窗分位数，合计每族 108 次。此后仅 GateMate 任务继续执行前述标记消融，沿用原 `recheck/` 路径及字段。
