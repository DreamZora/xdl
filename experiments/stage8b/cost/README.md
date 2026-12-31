# F19　全已知 RAM 轨迹的解释器成本

[同一个 RAM](../../../examples/storage/ram.xum) 设为 256 × 32 位、上升沿同步复位、`read_old`。唯一的源码差异是有无 `init DATA`。提供完整零镜像时，隐式沿解释器关闭表达式节点的未知位跟踪。无镜像时，即使运行中已写满全部地址，仍保留跟踪。[两侧存储端口](../../../src/sim/memory.rs)都保存每字的 `Bits.known`。这里测到的差异包括节点传播、端口控制检查和输出检查。

## 如何核对

[测量程序](../../../examples/storage_cost.rs)使用两份独立执行计划，均为 `u64` 算术、8 个槽和 1 条组合指令。每次重放重新创建实例，在开始、写满和结束时断言 `tracks_unknown()`。两侧复用同一组输入和独立的 `Option<u32>` 数组预期。未写满的字一旦被读取或部分覆写，预期生成立即失败。

1. 先复位一拍，再禁止读取，逐地址整字写满 256 拍。这 257 拍也查结果，耗时排除。
2. 计时 16,384 拍混合访问与最后 256 拍逐字读回。输入由固定种子 `0x81f192ab` 生成，覆盖同址读旧字、读保持、全写、禁写、交错与随机掩码、四次中途复位。两侧开始计时时存储内容已相同。
3. 计时区间只包围 `Interpreter::step_into` 循环和写入预分配的结果槽。每次在计时后逐拍核对沿前是否有效和沿前、沿后的 `q`，首拍仅检查无沿前样本和沿后零值。编译、模型初始化、输入生成、比对及文件读写均在区间外。

## 记录

前两批以 `a3907c7` 的 Rust 库构建默认 release，包含 `6abcda1` 的存储读取变更。后两批用 `29e324b` 的默认 release，在整机并行综合结束后重测。每批先各完整预热一次，再测 101 对，奇数轮先运行有镜像侧，偶数轮先运行无镜像侧。表中为每 16,640 拍的毫秒数，按纳秒升序取第 51 和 96 个样本。差和相对增量均先逐对计算，再取分位数。

| 原始样本 | 有镜像 P50 / P95 | 无镜像 P50 / P95 | 无镜像减有镜像 P50 / P95 | 相对有镜像的增量中位数 | 有镜像 3 × MAD / P50 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [首批](paired.csv) | 12.831 / 34.827 | 13.066 / 37.208 | 1.177 / 13.538 | 8.81% | 107.1% |
| [复测](repeat.csv) | 6.796 / 21.561 | 7.209 / 23.366 | 0.801 / 10.982 | 10.37% | 69.7% |
| [最终构建 A](final-a.csv) | 8.879 / 11.002 | 9.186 / 12.328 | 0.338 / 2.890 | 4.08% | 39.0% |
| [最终构建 B](final-b.csv) | 5.378 / 8.266 | 5.856 / 8.515 | 0.450 / 1.719 | 8.16% | 16.2% |

Linux 7.0.0-48-generic，Ryzen 9 7945HX，32 个逻辑 CPU，绑定 CPU 9，Rust 和 Cargo 1.93.1。首批与多个综合和测试任务同时运行，一分钟平均负载由 51.53 升至 52.45。GNU time 报告 CPU 占用 59%，720 次非自愿上下文切换。复测前后的负载均为 48.63，CPU 占用 90%，460 次非自愿上下文切换。最后两批的一分钟平均负载从 35.89 降到 35.18，CPU 占用均为 99%，分别有 29、21 次非自愿上下文切换。各批相对增量中位数都低于有镜像侧的[波动参考](../../../docs/stage-7d2f.md)。仅保留这条轨迹的观测值，无法据此认定固定开销。未测事件仿真、ORC、其他位宽或整机。

## 从仓库根复现

```sh
cargo test --locked --example storage_cost
cargo build --release --locked --example storage_cost
cat /proc/loadavg
/usr/bin/time -v taskset -c 9 target/release/examples/storage_cost > target/stage8b-cost.csv
cat /proc/loadavg
/usr/bin/time -v taskset -c 9 target/release/examples/storage_cost > target/stage8b-cost-repeat.csv
cat /proc/loadavg
python3 experiments/stage8b/cost/summary.py target/stage8b-cost.csv target/stage8b-cost-repeat.csv
python3 experiments/stage8b/cost/summary.py
```

短测仅跑 2 对，混合访问缩为 512 拍。另两次 release 命令输出完整 CSV，Linux 上可按可用 CPU 调整 `taskset`。GNU time 只测整个进程的调度情况。最后一条命令用 Python 3 标准库复算本目录的四份归档，并检查配对数量、轮次与先后次序。
