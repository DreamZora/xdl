# 88b　生成单元和线时核对旧追踪表

[88a 的两组双窗及边界输入](../../docs/stage-88a.md)原样保留。只在 RC2 `4332b874` 的独立副本试验。默认源码、发行包和借用映射的 Rust API 均不改。

## 实跑前固定判据

普通 Linux x86-64、Rust 1.99.0 默认 release，使用 88a 的[原版程序](../stage88map/README.md#计时前固定判据)与仅施加本轮补丁的无插桩程序。记录两程序、试验补丁和构建源码的摘要。每次运行使用空目录，保留全部结果，不筛选顺序或样本。

1. [严格解码差分](../stage83edge/)的 16 份产物、176 项核验和[多定义反例](../stage88map/edges.py)的 24 项诊断必须与原版逐字一致。额外在有存储器的下层检查字级和门级两张表的缺键、多键、等数换键、错误类型、空值和转义后重复键。覆盖实际 RAM 单元行号、错误的实体文件和多处损坏时的首错。首错、产物、退出值有任何差异都停止推荐。
2. 复用 [88a 边界输入与顺序](../stage88map/recheck.md#边界输入与测量约定)。Ram 单定义和 R6c 各以当前图、完整旧图和仅旧追踪表核验。两程序生成的全部产物、输入、诊断和行号变化应与 88a 记录相同。对每种组合先 AB 再 BA，GNU time 测全新进程的峰值，取每个身份两次中的最大值。六组试验峰值均须较同批原版降低至少 20%。旧图仍须拒绝，当前图须覆盖四份实体文件。截断 gates、优先报告旧表和恢复复核同样保留。
3. 沿用 [83 的两套交付配置](../stage83perf/)，对 R6c 的四格式和 N4b 的双 RTL 分别核验全部文件及映射，复查重排、过期选项和尾部重复键。原版和试验各跑一轮独立峰值。生成、核验和错误路径任一项峰值高于原版 110% 则注明风险，停止推荐。
4. 保存运行环境的负载与并发工具观察。边界输入的墙钟、CPU 各列两次中值，仅说明量级。此次不启动正式双窗，不判定速度、不改默认。即使全部通过，也只支持继续隔离实验，不能代替发行配置回归或复核既有停止项。

## 从仓库根复测

需要上述 Linux 环境、离线 Cargo 依赖、GNU time、Python 3.14、Git 完整历史和[原始工程依赖](../stage74/README.md)。以下 Bash 命令只取两份干净构建所需内容。已有的 88a 原版构建可直接传给 `--base`，两程序须位于各自源码的 `target/release/xdl`。采集时核对源码、程序及补丁摘要。这里把进程限制在逻辑核 2～5，核验使用其中最小编号的核，监测另占一个核。

```bash
set -eu
work=$(mktemp -d target/stage88b.XXXXXXXX)
for role in base trial; do
  mkdir "$work/$role"
  git archive 4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11 \
    Cargo.toml Cargo.lock build.rs src \
    examples/{adder,blink,clocks,counter,storage,stage54bind/local,orc_edits,orc_edits.rs,orc_replay.rs,engine_reuse.rs,profile_replay} \
    tests/{map_cli,storage_maps,direct_netlists,rtl_map}.rs | tar x -C "$work/$role"
done
patch -p1 -d "$work/trial" < experiments/stage88stream/stream.patch
for role in base trial; do
  (cd "$work/$role" && taskset -c 2-5 cargo build --offline --locked --release --bin xdl -j 3)
done
(cd "$work/trial" && cargo fmt --check && taskset -c 2-5 cargo test --offline --locked --release \
  --bin xdl --test map_cli --test storage_maps --test rtl_map --test direct_netlists -j 3)
taskset -c 2-5 python3 -m experiments.stage88stream --base "$work/base/target/release/xdl" \
  --trial "$work/trial/target/release/xdl" --out "$work/results.json.gz"
```

[采集程序](__main__.py)复用 [88a 两组边界的输入、采样与实体故障](../stage88map/limits.py)、[83 的控制和独立峰值](../stage83perf/__main__.py)。[带镜像 RAM 子模块](ram.py)分别开启和关闭注释，用生成的 `$mem_v2` 实体核对追踪坐标。每种模式核对 5 份产物、1 次通过和 34 次拒绝。

归档中的补丁摘要按实测时的统一差异格式计算。仓库中省略了空上下文行的空格，[摘要函数](__init__.py)计算前还原该标记。对干净副本应用现有补丁，已逐文件复核与实测 Rust 源码一致。

## 离线复核

```sh
python3 -m experiments.stage88stream.review
python3 -m unittest discover -s experiments/stage88stream -t .
```

[复核程序](review.py)默认读取[原始记录](results.json.gz)。追加 `"$work/results.json.gz"` 可复核新结果。逐项检查产物、变更计数、完整回执、样本顺序、监测和阈值，列表 `risks` 只对应本轮预登记的峰值条件。对照 88a 的两个正式窗口组及其风险请另运行 `python3 -m experiments.stage88map.recheck`。
