# 配置值直接按位存储：镜像交付的最后一段节省 21.84%～41.00%

**采用紧凑位值。** 四组设计从配置复查到镜像文件关闭均通过两窗筛查。最大的一项是 GateMate 单 LUT，从约 4.1 ms 降到 2.4 ms。**整条命令的等待和进程峰值都没有稳定改善。** 在耗时数秒的掩码 RAM 工程上，缩短约 2 ms 的末段不足以主导整程。

[Actions 53216331006](https://github.com/DreamZora/xumi/actions/runs/53216331006) · 2027-01-01～02 UTC · Xumi 0.1.0-alpha.1 · Rust 1.99.0 release · [预登记及复跑](../experiments/stage186/packed/README.md)

## 同一份配置只保留一种内部表示

[导线分页](stage-186-recheck.md#把未使用的导线留在空白页)缩短了寻路，却增加了随后分配位值数组的开销。[原生路径](../src/fabric/pir.rs)现在从[配置复查](../src/fabric/configure.rs)开始就按每字节八个地址存储，保留独立写入标记，以便区别显式零与未写。[编码器](../src/fabric/encode/packed.rs)直接读取这张表。位址与传输位序仍分开处理。

| 器件 | 旧值表 → 新值表，字节 | 单表以外的输入 | 该工程实际镜像，字节 |
| --- | ---: | --- | ---: |
| [HX8K-CT256](../experiments/stage186/packed/evidence/53216331006/ice40/devices.jsonl) | 1,079,808 → 134,976 | 双路 8 位计数，`xumi.toml --config split`，52 张表、16 个触发器 | 135,096 |
| [CCGM1A1-FBGA324](../experiments/stage186/packed/evidence/53216331006/gatemate/devices.jsonl) | 6,166,960 → 770,870 | 2,048 × 10 位掩码 RAM，26 张表、11 个触发器、一块 RAM | 48,130～49,456 |

值表列按器件位数和存储方式计算，不是进程内存读数。对外 Rust 接口仍用每位一个字节。下文把当前 PIR 路径和原始接口分开测量。

## 只改变位值表示和交接方式

A、R 为 [`30ade7c0`](https://github.com/DreamZora/xumi/tree/30ade7c0e9d169740f7ffd2a351a1bdc91e5180bd12745a6abd496e681257173) 的独立副本，B 为 [`1be9b520`](https://github.com/DreamZora/xumi/tree/1be9b520b06217aa9139716c774ce9fdb3f6404a82eccce8db91db3093f4abe2)。两者均已使用导线分页与打包写标记。每族各用一台 Ubuntu 26.04 运行器串行测量：[iCE40](../experiments/stage186/packed/evidence/53216331006/ice40/environment.json) 用 EPYC 9V74，[GateMate](../experiments/stage186/packed/evidence/53216331006/gatemate/environment.json) 用 EPYC 7763。第 0、1 窗分别绑定逻辑核 0、3。每窗九轮，种子 1、7、41 各三次，三臂轮换顺序。

[分段探针](../experiments/stage186/packed/probe.rs)另起进程，从当次交付网表和原始引脚重新布局布线。主项从 `Physical::verify` 计到 `Configuration::encode` 完成并将镜像写入新文件、关闭；包含复查，不含 STA、读回或 `fsync`。表中时间单位 ms，箭头为同轮基线 √(A×R) → B。节省按逐轮比值取中位数，不由表内两个中位数相除。每窗 P95 为最大值。

| 输入 · 窗口 | 复查 P50 | 复查至关闭 P50 | 复查至关闭 P95 | 主项节省 / 同版波动 | 95% 节省区间 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [HX8K](../experiments/stage186/packed/evidence/53216331006/ice40/summary.json) 单 LUT · 0 | 0.440 → 0.057 | 1.411 → 1.010 | 1.436 → 1.053 | 27.98% / 3.18% | 26.88%～28.84% |
| HX8K 单 LUT · 1 | 0.426 → 0.054 | 1.356 → 0.988 | 1.407 → 1.041 | 26.30% / 2.31% | 25.98%～28.33% |
| HX8K 双路计数 · 0 | 1.483 → 1.107 | 2.439 → 1.900 | 2.520 → 1.962 | 22.33% / 4.36% | 20.04%～23.40% |
| HX8K 双路计数 · 1 | 1.379 → 1.024 | 2.296 → 1.829 | 2.516 → 1.945 | 21.84% / 5.19% | 16.86%～24.03% |
| [CCGM1A1](../experiments/stage186/packed/evidence/53216331006/gatemate/summary.json) 单 LUT · 0 | 0.475 → 0.137 | 4.102 → 2.426 | 4.143 → 2.496 | 41.00% / 0.41% | 40.72%～41.61% |
| CCGM1A1 单 LUT · 1 | 0.465 → 0.136 | 4.105 → 2.444 | 4.180 → 2.543 | 40.46% / 0.72% | 39.69%～41.26% |
| CCGM1A1 掩码 RAM · 0 | 2.211 → 1.847 | 6.213 → 4.389 | 6.414 → 4.676 | 30.52% / 1.08% | 28.68%～31.06% |
| CCGM1A1 掩码 RAM · 1 | 2.311 → 1.775 | 6.291 → 4.338 | 6.405 → 4.900 | 31.17% / 1.27% | 30.42%～31.28% |

- 八行主项的节省均超过 5% 和同版波动，按种子分层重采样的区间下界为正，P95 均下降。GateMate 单表 18 次复查落在 0.129～0.160 ms；**本轮同机对照**为 0.440～0.566 ms，不能拿[上次不同探针的 2.441～2.530 ms](stage-186-recheck.md)当作基线。
- 单看编码至关闭，HX8K 单表两窗的配对变化为 −0.85% / +0.07%，未过线，收益主要来自复查。双路计数节省 13.91% / 13.84%，GateMate 单表和 RAM 均节省 35% 以上。这段已包含在主项中。

## 完整 CLI：总等待没有跨窗提速，个别交付更慢

每轮从新进程启动计到产物发布并退出，含沙箱、读包和全部实现步骤。峰值为隔离环境中 Xumi 进程的最高驻留集。每格按窗口 0 / 1 排列，变化为逐轮 B 相对 √(A×R) 的中位数，正号表示变慢。

| 输入 | 墙钟 P50，ms | 配对变化 | 同版波动 | 候选峰值 P50，MiB |
| --- | ---: | ---: | ---: | ---: |
| HX8K 单 LUT | 271.0 → 269.8 / 263.2 → 262.8 | +0.18% / −0.28% | 0.68% / 1.54% | 150.37 / 150.38 |
| HX8K 双路计数 | 366.0 → 360.7 / 359.8 → 354.0 | −1.03% / −0.83% | 1.84% / 1.27% | 153.96 / 153.92 |
| CCGM1A1 单 LUT | 1,047.4 → 1,044.8 / 1,049.9 → 1,050.9 | −0.49% / −0.19% | 0.37% / 0.63% | 546.23 / 546.20 |
| CCGM1A1 掩码 RAM | 3,630.2 → 3,854.9 / 3,754.5 → 3,743.2 | +1.77% / −0.80% | 1.44% / 2.15% | 549.27 / 549.26 |

各组峰值的配对变化均不足 0.04%。墙钟与峰值均未触发[跨窗退化线](stage-186-bench.md#预登记--2027-01-01)。有四个单轮配对慢了 5% 以上：

- [掩码 RAM 第 0 窗](../experiments/stage186/packed/evidence/53216331006/gatemate/rows.jsonl#L49-L54)第 8 轮、种子 7 从 3,197.18 增至 4,034.82 ms（+26.20%）；实际进程 CPU 时间也从 A/R 的 3,160 / 3,200 增到 4,010 ms。第 3、9 轮种子 41 分别慢 5.10%、12.93%。第 1 窗未复现。第 0 窗逐对多等的中位数为 66.07 ms；表内两列 P50 各自取中位数，不能相减得到配对值。
- [HX8K 单表第 1 窗](../experiments/stage186/packed/evidence/53216331006/ice40/rows.jsonl#L94-L96)第 5 轮、种子 7 从 259.02 增至 283.77 ms（+9.56%）。第 0 窗未复现。以上四轮的产物均与基线一致。探针另起进程，无法定位这四次 CLI 的额外等待。

两族各 108 次交付均通过。逐次比对网表、布局和镜像，再核对约束、资源、开关和时序分析。每次探针还从全图出边逐位复查，再经旧字节接口重编码，比对内存与落盘镜像。[iCE40](../experiments/stage186/packed/evidence/53216331006/ice40/deliveries.tar.xz) 和 [GateMate](../experiments/stage186/packed/evidence/53216331006/gatemate/deliveries.tar.xz) 原件包含本次输入及每个设计、种子的参考交付。逐字节一致不代替独立器件解码，另见[两套解包程序的无板回放](../experiments/through197/kits/README.md#直接比较面积档与时序档--53216334886)和[对应修订的常驻改稿](stage-193-results.md#第三轮紧凑配置下的常驻交付与重启恢复)。

## 原四包复跑：改用开发起点作基线

[原始入口](../experiments/stage186/benchmark/README.md)仍以 [`f2976c1e`](https://github.com/DreamZora/xumi/tree/f2976c1e3f6f32b6db91119f777f2a2f0891092a5832df428eb4f3a1aabbf91c) 对照同一 B。其探针的配置时间测的是每位一个字节的公开接口，不能替代上面的 PIR 分段时间。以下是单 LUT **整程**的累计节省，含装载、搜索等多项改进。

| 器件 | 窗口 0 | 窗口 1 |
| --- | ---: | ---: |
| [HX1K-TQ144](../experiments/stage186/packed/evidence/53216331006/ice40/bench/summary.json) | 16.09% | 19.70% |
| HX8K-CT256 | 18.06% | 18.40% |
| UP5K-SG48 | 20.09% | 21.33% |
| [CCGM1A1-FBGA324](../experiments/stage186/packed/evidence/53216331006/gatemate/bench/summary.json) | 35.18% | 35.97% |

[252 次 iCE40](../experiments/stage186/packed/evidence/53216331006/ice40/bench/rows.jsonl)与 [108 次 GateMate](../experiments/stage186/packed/evidence/53216331006/gatemate/bench/rows.jsonl)均通过，含原 48 个复杂设计与种子组合。另做 [54 次 HX8K 审计原稿](../experiments/stage186/packed/evidence/53216331006/ice40/bench/audit/summary.json)，两窗配对节省 18.93% / 18.04%，未重现[历史 21.47% 退化](stage-186-bench.md#hx8k-原稿把单次异常交付放入两个独立窗口)。这组筛查不判厂商速度、板上行为或物理时序。
