# 放置剪枝：先要求站点逐个不变

2027-01-01 · 预登记基线 `31237d1289e5e0c9a443b91530cd53d6dff3112280bf362ce2bbdd0c0df186ed` · [第 192 阶段](../../../docs/roadmap.md#从算法改进到厂家对照)的公开消融。

问题：器件上有数千个同类站点时，能否少算站点代价，仍选中原来的合法最小值？按[原代价](../../../docs/studies/fabric-speed.md#打包与放置少查站点给难放的逻辑留空间)，输入压力和种子扰动都非负。目标到列的水平距离、到列内同坐标组的曼哈顿距离，分别是两层下界。只有下界**严格大于**已找到的合法代价，才能跳过其余更远的候选。同分回到原器件顺序；距离不限制布线，不能把地理邻近当作时钟可达。

## 先排除两种误剪

[Yosys #6151](https://github.com/YosysHQ/yosys/issues/6151) 的形式后端遗漏约束，[修复与回归](https://github.com/YosysHQ/yosys/pull/6164/files)改为显式拒绝不支持的单元。这里不使用该后端；对应的风险是用不合法近点的代价剪掉远点，或建索引时丢弃共享占用条件。[RapidWright #1412](https://github.com/Xilinx/RapidWright/pull/1412) 的局部撤销涉及恢复树弧与固定弧；这里不撤销支路，放置每次从空占用开始。

- **同分与次序。** 两个可用点在同一轴的 0 和 4，较近者排在原器件顺序后面。令较远者的扰动为零，较近者为 `j`，目标取 `(4-j)/2`。两者总分相同，较远者恰好命中下界，必须改选原序靠前者。横纵两轴都测；封住远点后应选近点，撤回恢复。另测负坐标、重合位置、分数目标与组内压力。
- **跨区冲突。** 同一驱动连接多个负载，近点与端口争资源或要求相反配置，远点合法；封住最后一个必需远点必须失败，恢复后重现原解。伪造一处近点，即使导线相同，原配置检查器也须拒绝。另跑[时钟极性与站点共享](../../../tests/fabric_pnr.rs)。
- **工作量。** 640 个分散站点，按不同坐标依次放 544 个单元（85%）。间隔至少 4，每个目标恰有一个尚未占用的站点，扰动小于 2；每次只应评估该点。全扫为 348,160 次。每一步用原器件顺序扫描全组，对照站点及配置写入；不能用最终线长代替逐步结果。无合法解也要比对。

## 真实器件的配对筛查

使用[已核对的 schema 1 数据](../../../.github/targets/README.md#下载和复核原生数据)，每族一台 Linux Actions 运行器。iCE40 取 HX8K-CT256 的 [TraceTop split 双路计数](../../../examples/mapping/xumi.toml)；GateMate 取 CCGM1A1-FBGA324 的 [2048 × 10 掩码 RAM](../../stage181/masked_bank.xum)。沿用 186 的引脚、工程、时钟和种子 1、7、41。每次隔离启动 `xumi implement`，网表、布局和镜像必须逐字节相同，资源、约束、开关数、时序分析和器件身份保持。实板、常驻首次及热编辑不在本次筛查内。

- 为隔离其他阶段的并行修改，A、R 是同一构建的独立副本，取受测提交，只将放置器替换为上述基线原文件；B 是原样受测提交。三组均为锁依赖的 release 默认构建，生产命令不插桩。核对首份成功交付后，以同版 Rust 探针从真实网表再次布局布线，测量不含读包的搜索时间和含建索引的总时间，并对照实际布局和镜像。
- 候选另以仅测试版启用的计数器重放各个种子，包括重试。逐单元核对全扫，记录站点代价评估数及兼容性检查数。两题三种子均须实测少算，兼容性次数另列。计数重放不计入生产；产物相同不替代单独的[独立镜像解码](../../../.github/targets/README.md#原生镜像的数据与解码判据)。
- 沿用[186 配对方法](../../../docs/stage-186-bench.md)，同机首尾两核各独占一窗，每窗九轮 A/R/B 交错，三种子各三对。每次 CLI 或探针限时 240 秒，缺样、超时或失败保留并停止，不从剩余样本推断改善。记录各组、配对基线的 P50、P95、最大值和逐轮原值。主项是已建索引后的放置与寻路（包括全部重试）；另列含索引的时间、完整命令墙钟、CPU 时间与峰值内存。
- [筛查标准](../../../docs/studies/fabric-benchmark.md#怎样才叫快过厂家)：两窗分别要求配对中位节省超过 5% 和同版波动，按种子分层重采样的 95% 节省区间下界大于零，P95 不升。整程或峰值连续两窗上升超过 5% 和同版波动需定位。工作量、搜索时间、完整交付分别判断；不能据此认定整个 192 完成或胜过厂商。

## 在 Actions 复跑

手动 CI 选择 `validation=targets`、`target_scope=192`。[首次结果](../../../docs/stage-192-placement.md)保留[实测修订、环境、原始样本、汇总与各种子交付报告](evidence/53171838912/)。完整运行附件还包含 `inputs`、实际网表、布局和镜像。

仓库根使用完整历史、Rust 1.99.0、Python 3.11+、bubblewrap、GNU time、ldd 以及至少两个可用逻辑核。先按[器件任务](../../../.github/targets/README.md)准备本族数据，`FAMILY` 为 `ice40` 或 `gatemate`，`DATA_ROOT` 指向含 `SOURCES` 和器件目录的根。构建和输出目录不能已存在，父目录须存在。

```sh
cargo test --locked --lib fabric::pnr::place
cargo test --locked --test fabric_pnr --test fabric_configuration --test implement
bash experiments/stage192/placement/build.sh "$RUNNER_TEMP/pir192-place"
python3 -B -m experiments.stage192.placement --build "$RUNNER_TEMP/pir192-place" \
    --family "$FAMILY" --data-root "$DATA_ROOT" --out "$RUNNER_TEMP/evidence/placement"
```

[构建脚本](build.sh)用同一份[分段探针](../../stage186/benchmark/fabric_measure.rs)编译两版独立程序，均使用共享入边索引。最后一条命令在两个窗口结束后，自动用测试构建运行 [`delivered_placement_work`](../../../src/fabric/pnr/place/tests.rs)，不把核对全扫的开销混入计时。

**重建检查（`7babd6ec`）。** Cargo 的测试过滤器只筛选运行项，构建时仍要展开整个库的 `include_str!`。原来的独立源码目录只带了 91 的两个样例，缺联合分配、连续选档等测试文件。复测须用同一提交的样例，不能读原工作区，也不能略过 `--lib`。两族都要从归档构建成功，按上述原判据完成全部三种子工作量复查与两窗交付。

- `environment.json` 的 `source` 是公共源码修订，`placer` 是放置器来源修订。`inputs` 是电路和约束；`products/<seed>` 保留每个种子的首份交付，其他 17 份逐一核对。
- `rows.jsonl` 按执行顺序写入 54 条样本及首错（若有）。`indexed_route_ns` 从已建入边索引计到返回布局和路径；`pnr_ns` 另计索引构造。`wall_ns`、`cpu_ns`、`peak_kib` 只量隔离命令。墙钟从外层提交输入到退出，含沙箱和交付落盘；CPU 与峰值由沙箱内 GNU time 直接测 xumi 子进程，不取 bubblewrap 监控进程的资源值。
- `summary.json` 的 `work` 分种子列出放置尝试次数、含重试的单元数、原扫描与实际评估数（`full`、`evaluated`）及兼容性检查数（`full_checks`、`checks`）。`windows` 的 `change` 为相对变化，负值表示减少；`search_improved` 只判搜索，`investigate` 标明跨窗超线的整程或峰值。
