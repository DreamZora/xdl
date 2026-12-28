# 88a　逐定义核验 netmap 的独立试验

固定 [RC2 源码](../../docs/stage-83.md) `4332b874`，使用普通 Linux x86-64 默认 release，Rust 1.99.0。两个干净副本做单因素比较。[试验补丁](trace.patch)只改 CLI 的 netmap 核验及对应构造器。双 RTL、借用映射的 Rust API、映射生成的格式和所有实际文件检查保持原样。目标是减少同一时刻保留的追踪表，尤其是多定义工程。单个定义占据大部分追踪表或所有表都已过期时可能无收益。

## 从仓库根复测

使用已有离线依赖和完整 Git 历史。需要 Python 3.14、GNU time、[原始工程工具](../stage74/README.md)和 Linux。下文保留同一个 shell 里的 `work` 变量。

```sh
set -eu
work=$(mktemp -d)
for role in base trial; do
  mkdir "$work/$role"
  git archive 4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11 | tar x -C "$work/$role"
done
patch -p1 -d "$work/trial" < experiments/stage88map/trace.patch
patch -p1 -d "$work/trial" < experiments/stage88map/time.patch
for role in base trial; do
  (cd "$work/$role" && cargo build --offline --locked --release --bin xdl -j 3)
done
base="$work/base/target/release/xdl"
trial="$work/trial/target/release/xdl"
sha256sum "$base" "$trial"
python3 -m experiments.stage83edge --base "$base" --trial "$trial" --out "$work/edge.json"
```

首轮探索使用[复评](../../docs/roadmap-review-rc2.md)三个系统，额外用一层工程子目录写产物，已观察到单次核验峰值降低。后续独立峰值实验恢复复评的目录布局，核对三组输入、各产物字节及核验回执。另对逐定义表作未命中、删除、增加、非对象、错误符号、过期与首错优先级测试。探索结果不计入正式双窗。

## 计时前固定判据

采用[第 83 阶段原合同](../stage83perf/README.md)首组完整双窗。只在试验副本以 [time.patch](time.patch) 把基线身份换为本次 `4332b874` 默认 release 的摘要。试验程序的 SHA-256 固定为 `6f3fbf28a61fcdf9684bba06e92952f04e8db068599e534ddc65c7255ef227b6`，基线 `5634fb9161176bcf95a9c45fca8aa7fd021a7d867f8fd2afb54bed45ebe3527c`。使用相同 CPU 10、12 对调和私有调度组，分开记录共享主机和低干扰条件。数据目录不得复用。

```sh
test "$(sha256sum "$trial" | cut -d' ' -f1)" = 6f3fbf28a61fcdf9684bba06e92952f04e8db068599e534ddc65c7255ef227b6
(cd "$work/trial" && python3 -m experiments.stage83perf --base "$base" --trial "$trial" --out "$work/results")
(cd "$work/trial" && python3 -m experiments.stage83perf.report "$work/results") > "$work/summary.json"
```

- 目标路径为 R6c 四格式。核验独立峰值至少减少 20%，原样、重排、交付的双窗口墙钟与 CPU 若未同时符合原提速门槛，不能宣称加速。额外用 N4b 四格式和 R8 四格式交叉核对峰值，不能用改变工作量的结果代替计时。
- **N4b 双 RTL 是未改的对照路径。** 原合同要求其也提速。报告完整保留原 `stop`，分开说明该对照与 R6c。两个工程的每一项均复查超过 1.10 的同版噪声、超过 `max(1.05, 同版噪声)` 的中位比、双窗重复尾部和独立峰值超线，包括旧图和尾部重复键。任何一项触发则继续隔离，禁止用内存下降掩盖错误路径退化。
- 本轮不改变默认实现。若满足上述判据，另行评估是否纳入源码、复测实际交付包与相关配置。不能用普通 release 的结论替代发行版验收。

## 分开验证峰值和两棵树的存活期

沿用上方目录。在另外两份源码中增加 [Linux RSS 探针](rss.patch)，不对这些二进制计时。复测时无需重复运行双窗即可独立复核此项。

```sh
for role in base trial; do
  stage="$work/$role-probe"
  mkdir "$stage"
  git archive 4332b874a9a8b9724f97278b780ccf854312d108464c30277e9e77d2f0190d11 | tar x -C "$stage"
  if [ "$role" = trial ]; then patch -p1 -d "$stage" < experiments/stage88map/trace.patch; fi
  patch -p1 -d "$stage" < experiments/stage88map/rss.patch
  (cd "$stage" && cargo build --offline --locked --release --bin xdl -j 3)
done
python3 -m experiments.stage88map "$work" "$work/peak.json"
```

- 两个普通 release 在 Pair 上比较四类产物、映射和实际文件。分别对空表与含单元的特化注错，[24 个改动](edges.py)对照完整错误消息，保留多项同时不符时的接线和参数优先级。
- 用[原始工程](../stage74systems/)和 83 的 14 组归档确认三套源文件、镜像和激励身份。工作目录名改为固定的 `systems-stage88a`，避免注释路径影响两次复测的摘要。保持原有嵌套层次和文件长度。这部分只检查导出与核验，未运行激励。
- 对每个工程、每份普通程序，在各自生成的四份文件和 netmap 上独立核验一次，以 GNU time 的 %M 分别记录 netmap 生成与完整核验的峰值 KiB。使用同版探针再核验一次，回执逐字节相等。报告中的 profile 按阶段存储 [当前 RSS, 累计高水位]，单位 KiB。已释放的堆内存可能仍在进程中，RSS 不能直接换算为存活对象字节数。

## 离线复核

```sh
python3 -m experiments.stage88map.review
python3 -m unittest discover -s experiments/stage88map -t .
```

[复核程序](review.py)检查原始双窗、配对顺序、程序摘要、命令和峰值，重新计算原有报告的完整停止清单与本次风险。未改动的双 RTL 也保留原先的加速要求。输出的 `risks` 列表单独指出噪声或回退风险，即使原组要求加速而结果不确定，也保留原组的 `stop`。两者判据见上文。独立峰值和 24 组首错记录连同 83 的原始差分核对，复算不运行编译器。
