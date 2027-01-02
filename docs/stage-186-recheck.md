# 为何只多选一条开关，配置复查却多等了约 2 毫秒？

[原单表测量](stage-186-bench.md) · [预登记与复跑](../experiments/stage186/recheck/README.md) · [Actions 53206968125](https://github.com/DreamZora/xumi/actions/runs/53206968125/job/164766809695)

**差距主要出在返回位值数组的零初始化。** 2027-01-01 在同一台 EPYC 9V74 主机上重现了 [12f46b5b 的两簇等待](https://github.com/DreamZora/xumi/actions/runs/53201740583)。[新实现](../src/fabric/configure.rs)保留调用方所需的完整位值数组，将另一张“是否已写入”表按 64 位字打包。它减少了工作区和配对等待，但没有消除第一张表的分配差异。

## 单独替换写标记

[受测程序 1e9861ac](../experiments/stage186/recheck/evidence/53206968125/revision) 对照同修订仅还原 `886fe7ae:src/fabric/configure.rs` 的构建。Rust 1.99.0 release，glibc 2.43。使用 [CCGM1A1-FBGA324 三种子的单 LUT 交付](../experiments/stage186/recheck/evidence/53206968125/single_lut.tar.xz)。[54 次未插桩探针](../experiments/stage186/recheck/evidence/53206968125/rows.jsonl)分别用真实网表重新布局布线，逐字节比较布局和镜像。表中为同轮两份对照的几何均值 → 候选，单位 ms；[配对汇总](../experiments/stage186/recheck/evidence/53206968125/summary.json)按九组三臂比值的中位数计节省。每个窗口 P95 即最大值。

| 操作与逻辑核 | P50 | P95 | 节省 / 同版波动 | 95% 节省区间 |
| --- | ---: | ---: | ---: | ---: |
| 配置复查 · 0 | 2.250 → 2.103 | 2.318 → 2.132 | 7.77% / 1.17% | 6.82%～14.34% |
| 配置复查 · 3 | 2.279 → 1.969 | 2.309 → 2.113 | 11.62% / 1.30% | 7.83%～13.57% |
| 复查至镜像关闭 · 0 | 4.856 → 4.588 | 4.916 → 4.626 | 5.58% / 0.38% | 5.39%～6.07% |
| 复查至镜像关闭 · 3 | 4.866 → 4.452 | 4.969 → 4.584 | 6.83% / 0.44% | 5.77%～8.58% |

- 每次复查的写标记由 6,166,960 字节降至 770,872 字节。地址 63、64、128 可独立覆盖默认值；两个来源分别写低再写高、写高再写低，仍按请求顺序定位首个冲突。撤回恢复。见[跨字回归](../tests/fabric_configuration.rs)与 [549a0748 的 PIR 专项](https://github.com/DreamZora/xumi/actions/runs/53206489166/job/164765293206)。
- [原 186 的 108 次独立交付](../experiments/stage186/recheck/evidence/53206968125/bench/rows.jsonl)也均通过。[相对 f2976c1e 的单 LUT 整程](../experiments/stage186/recheck/evidence/53206968125/bench/summary.json)两窗分别节省 35.55% / 35.11%，峰值节省 14.69% / 14.70%。这是累计改进，不是单独打包写标记的收益。未测常驻、热编辑和实板。

## 从申请数组到实际清零

[24 个定位进程](../experiments/stage186/recheck/evidence/53206968125/allocations.jsonl)单独观察两次分配，不计入上表。两份实现都使用同样的零初值。原标记实现的默认分配器下：

| 种子 | 选中开关 / 必查入边 | 位值数组申请耗时 | 位值数组的次缺页数 | 写标记申请耗时 |
| --- | ---: | ---: | ---: | ---: |
| 1、41 | 35 / 191 | 1.880～2.038 ms | 1,351～1,352 | 0.174～0.185 ms |
| 7 | 34 / 182 | 0.020～0.027 ms | 2 | 0.054～0.060 ms |

- 只计第一张表的分配，尚未遍历任何入边，就能重现差距。换成打包标记后，种子 1、41 的第二次分配降至 0.023～0.024 ms，第一张表仍有 1,351～1,352 次缺页。种子 7 第二张表则仍有 34 次缺页。
- 把诊断进程的 [glibc 映射阈值](https://sourceware.org/glibc/manual/latest/html_node/Memory-Allocation-Tunables.html)固定在 128 KiB 后，两次分配都出现新映射，分别只有一次次缺页，两种实现所有种子的复查耗时落到 0.116～0.161 ms。对照支持前序分配影响清零代价；它改变了整个进程，不能具体指认某个已释放的块，也不能将这份等待计为默认程序的成绩。生产命令没有设置分配器参数。

## 把未使用的导线留在空白页

[Actions 53210855022](https://github.com/DreamZora/xumi/actions/runs/53210855022) 以 [a5daf42f](../experiments/stage186/recheck/evidence/53210855022/gatemate/revision) 在相同的默认算法和入边索引上，只替换 `src/fabric/pnr.rs`。对照取 `057a3677` 的逐线数组，两版都用上面的打包写标记。**采用分页。** [两族单表](../experiments/stage186/recheck/README.md#追加消融--按实际写入的导线分配占用记录)和 GateMate 的 2,048 × 10 位掩码存储都减少了搜索等待；HX8K 双路计数没有通过改善线。另有一部分时间转移到随后的配置分配。

原[导线占用表](../src/fabric/pnr.rs)即使只有一张表和三条网，也要为 GateMate 的 1,825,443 根导线逐个写入空记录。新表按 64 根导线分组。只读遍历共享一份空白，写入端点、临时路径、使用数或冲突罚分时才分离。记录仍保留原始网络号，不用编号上界换空间；读路径多一次间接寻址，密集设计不保证更快。

[HX8K 两窗明细](../experiments/stage186/recheck/evidence/53210855022/ice40/pages/summary.json)使用 EPYC 9V74，[CCGM1A1](../experiments/stage186/recheck/evidence/53210855022/gatemate/pages/summary.json)使用 EPYC 7763，均为 Rust 1.99.0、glibc 2.43。每族 108 次探针都与该轮 CLI 的布局和镜像逐字节一致。每格先列逻辑核 0，再列逻辑核 3。搜索从建完索引计至放置与布线完成，包含重试；含索引一列另计构造，不能相加。

| 输入 | 搜索 P50，ms | 搜索节省 / 同版波动 | 含索引节省 |
| --- | ---: | ---: | ---: |
| HX8K 单 LUT | 7.79 → 6.41；7.81 → 6.45 | 18.39% / 1.20%；18.08% / 0.41% | 6.15%；5.49% |
| HX8K 双路计数 | 83.30 → 76.44；81.28 → 78.28 | 4.60% / 5.67%；3.99% / 2.18% | 4.18%；2.95% |
| CCGM1A1 单 LUT | 76.95 → 46.21；76.09 → 45.76 | 39.88% / 0.58%；40.27% / 1.24% | 18.66%；17.74% |
| CCGM1A1 掩码 RAM | 2,262.50 → 2,049.05；2,154.84 → 1,957.70 | 9.13% / 2.90%；9.48% / 0.90% | 8.75%；9.08% |

- 两族单表、掩码 RAM 的搜索和含索引时间均通过两窗门槛，搜索的 95% 节省区间下界分别至少为 17.35%、38.67%、9.00%。[双路计数](../experiments/stage186/recheck/evidence/53210855022/ice40/pages/rows.jsonl)第二窗 P95 从 85.99 增至 91.22 ms，节省区间 −1.62%～4.97%。
- **复查开销增加。** HX8K 单表的两窗复查 P50 从 0.044 / 0.041 增至 0.314 / 0.307 ms，计至文件关闭多 0.266 / 0.267 ms；双路计数计至关闭增加 8.03% / 10.57%。[GateMate RAM](../experiments/stage186/recheck/evidence/53210855022/gatemate/pages/rows.jsonl)复查由 2.136 / 2.054 增至 2.522 / 2.473 ms，计至关闭增加 10.24% / 11.22%。未用这批时间推断整程提速。
- 原来相差约 2 ms 的 GateMate 单表三种子，本次 18 次复查均在 2.441～2.530 ms，**快的那组也变慢了**。[分配记录](../experiments/stage186/recheck/evidence/53210855022/gatemate/recheck/allocations.jsonl)中默认分配器下三种子的位值数组均有 1,351～1,352 次缺页。只还原写标记的[第二次消融](../experiments/stage186/recheck/evidence/53210855022/gatemate/recheck/summary.json)仍测得打包可节省 12.26% / 10.86% 的复查时间；这次计至文件关闭只节省 3.66% / 2.61%，未过线。
- [原四器件回归](stage-186-bench.md)的 [252 次 iCE40](../experiments/stage186/recheck/evidence/53210855022/ice40/bench/rows.jsonl)与 [108 次 GateMate](../experiments/stage186/recheck/evidence/53210855022/gatemate/bench/rows.jsonl)交付均保持网表、布局与镜像，包含原 48 份复杂电路。相对起点 `f2976c1e` 的单表整程两窗各款分别节省 14.81%～31.88%，不限于本次修改。另有 [54 次 HX8K 原稿](../experiments/stage186/recheck/evidence/53210855022/ice40/bench/audit/summary.json)通过，未计入 252 次。
- [初次专项](https://github.com/DreamZora/xumi/actions/runs/53210694695)在 Clippy 检查时提示显式说明共享初始化；单独命名空白页后的 [472814ed](https://github.com/DreamZora/xumi/actions/runs/53210992237/job/164779557651) 通过。逐页写满、回退、默认开关、共享冲突及多线程支路结果均按原预期检查。上述计时只对应默认整网，未测常驻、热编辑、板上或厂家速度。

## 把位值本身也按位存储

[同机对照 `30ade7c0` → `1be9b520`](stage-186-packed.md)保留分页和写标记，改由 PIR 直接交接紧凑值表。两族单表和两项复杂负载从复查到文件关闭节省 21.84%～41.00%；完整 CLI 未证实提速。新对照从生产路径的物理复查开始，旧探针继续测公开的逐位字节接口。
