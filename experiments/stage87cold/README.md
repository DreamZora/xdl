# 87d　首次两行建计划与相同工程的重复构建

## 采集前登记

[87c](../../docs/stage-87c.md#较低负载下的同预算复测) 在流水及配对的首次两行请求中各有一项墙钟 P95 超过 5%。这条请求前已有一次不含激励的源码构建。首次建立仿真计划与首次建立工程需要分开核对。[87b 的旧探针](../stage87decode/build.py)在本机试查时，首次两行的字值解码仅约 2～6 µs，读入与建模合并约 28～77 µs。原 model 段混合了工程再次构建、层次展开和首次建计划。旧探针没有分辨出这些环节，不据此归因。

- 仅在 RC2 源码 `4332b874` 的隔离副本，试验 87b 的 1～19 位十进制转换与上次完整工程输入相同的快速复用。V1 重新读入源文件、激励、镜像与约束，依然解析库候选并验锁。逐项比较顶层路径、显式参数、全部源路径与文本、已选库映射、镜像、外部约束。上一次通过硬件与时序检查的工程才可命中。其余仍走原有增量构建，诊断、定义顺序、实际计划命中及采样历史均不得改变。另以变化、错误、恢复与冷建验证复用边界。候选不提前建立仿真计划，不改默认程序。
- 定位用三个静态插桩版本，分别为原版、只换解码、解码并复用。Linux CPU 14 各组 60 轮，六种次序各 10 轮。每次新进程单独测试两条路线。一条先构建源码、再请求首次两行和复用两行。另一条直接请求首次两行、再请求复用两行。重新核对两条路线的每条完整回复。按服务端分段记录文件读取与请求检查、工程、展开、程序和状态准备、逐行解码、校验、执行、比对、编码、收集、重组与回传。分开记录真正首次建工程和再次提交同一工程。服务端写出和客户端读完可能重叠，不相减求网络开销。插桩与共享环境数据只定位，不能判定新实现是否提速。
- 无插桩正式窗口等同机其他正式采集结束并安排轮次，开始前检查一分钟负载严格小于 12。只启动一组，保留全部轮次及异常。沿用 [87c 五轨合同](../stage87mixed/README.md#样本与判据)，A 为 RC2 实包，R 为逐字节一致的独立重建，B 为本次组合试验，LLVM 仍为原版功能对照。输入、预期、错误前缀、显式重试、控制与请求顺序均须和低负载复测相同。CPU 10、12 依次各 102 轮，五组每轮各三方七次请求。每窗每组分别比较两次长重放的墙钟和子进程 CPU 收益及同版波动。70 项墙钟 P95 和 70 项最大累计 VmHWM 各与较大基线比较，超过 5% 即风险。包括源码冷建、首次建计划、长重放、两行复用、首差、两行修复和再次长重放。任何风险、功能差异或长项未确认都保留默认。低负载 87c 样本只用于比较失败位置。

## 补充内存反例登记

新路径保存上次的显式参数和所有已解析的库键。真实轨迹至多只有少量库，不能据此推断大量额外显式映射的代价。补查同一两级流水，单独提交 0、64、1,024、8,192、32,768 个未导入的合法逻辑库键。每个 V1 进程依次构建、重复同一份输入、换一批同数量的键、清空键、执行两行。新进程按 A/B/R、B/R/A、R/A/B 三轮轮转。每步比对完整回复，Linux 每步读取子进程累计 VmHWM，按各自三轮最大值与较大基线比较，超过 5% 单列峰值反例。只作内存与边界检查，不计时、不替换原五轨判据。库名不会触发隐式搜索。规模指显式绑定数量，与实际导入的库数分开。

## 第二版启动前登记

[额外库键反例](bindings.json)在 1,024 个键开始越线。首版停止，不运行无插桩正式计时。原始读数中的 9 次下降也保留，逐点报告，另查全过程已观察到的最大值。不得把清空后的下降解释成释放量。

第二版 [bounded](bounded/reuse.patch) 不保存额外参数或库键表。用枚举记住上次调用的三种情况。没有逻辑绑定且无参数覆盖时，下次也必须没有覆盖。没有逻辑绑定且所有参数都显式提供时，下一次显式参数表须与上一次已保存的根模块完整参数表完全相等。其他情形一律走原构建，仍支持部分覆盖和显式库绑定。顶层、全部源码、镜像、约束仍逐一核对，不改复用以外的构建规则。保留 87b 原十进制转换。按前述判据复跑全部 96 步、5 档内存反例和分段定位。若任一功能或内存反例未过，保留失败并停止。正式计时只验这份第二版，旧样本和程序分别核对身份。

## 从仓库根复核

离线使用 Python 3.14。前两条分别审查首版和第二版内存反例，分段探针同样分两版。96 步首版见[原对照](../../docs/stage-87edges.md)，第二版再核对 20 次参数过渡。正式计时只看第二版。

```sh
python3 -m experiments.stage87cold.bindings
python3 -m experiments.stage87cold.bindings --bounded
python3 -m experiments.stage87cold.probe
python3 -m experiments.stage87cold.probe --bounded
python3 -m experiments.stage87cold.edges
python3 -m experiments.stage87cold.arguments
python3 -m experiments.stage87cold.report
python3 -m unittest discover -s experiments/stage87cold -t .
python3 -m unittest discover -s experiments/stage87mixed -t .
```

重新采集需 Linux x86-64、可绑核窗口、完整 Git、Rust 1.99、Cargo 离线依赖和 [83 静态实包和 LLVM 版](../stage83build/README.md)。用新的空目录。每版构建先核对静态原版与实包摘要，再生成无插桩组合试验和三个插桩程序。未启用 LLVM 的五份临时程序都不用于交付。只要 Rust 编译器、依赖或生成的程序摘要变化，已有测量不能作为这些程序的验收。

```sh
work="$PWD/target/87d-repeat"
mkdir "$work"
base="$PWD/target/p83build/one/dist/kit/xdl"
llvm="$PWD/target/p83build/one/jit/release/xdl"
python3 -m experiments.stage87cold.build "$work/first"
python3 -m experiments.stage87cold.build "$work/new" --bounded
cmp "$work/first/builds.json" experiments/stage87cold/builds.json
cmp "$work/new/builds.json" experiments/stage87cold/bounded/builds.json
python3 -m experiments.stage87cold.bindings "$work/key1.json" --build "$work/first" --base "$base"
python3 -m experiments.stage87cold.bindings "$work/key2.json" --build "$work/new" --base "$base" --bounded
python3 -m experiments.stage87cold.probe "$work/probe1.json.gz" --build "$work/first"
python3 -m experiments.stage87cold.probe "$work/probe2.json.gz" --build "$work/new" --bounded
python3 -m experiments.stage87cold.edges --rc2 "$base" --candidate "$work/first/fast"
python3 -m experiments.stage87cold.arguments "$work/edits.json.gz" --programs "$base" "$work/new/fast"
python3 -m experiments.stage87cold "$work/new" "$base" "$llvm" --check
```

两版的 Rust 单测还需要补齐下列测试输入。验证构建目录中最后留下的无插桩试验源码。对合并前的改动只核对 project.rs 的 rustfmt。为复用原解码源码摘要，vectors.rs 保留了 87b 十进制转换的一行长表达式，整棵隔离目录执行 `cargo fmt --check` 会提示该处换行。仓库中真实 Rust 源码未变。

```sh
for variant in first new
do
  tree="$work/$variant/tree"
  git archive 4332b874 experiments/hierarchy_probe experiments/stage6b/fixtures \
    experiments/round3/scaling experiments/stage44b experiments/stage44c/fixture \
    experiments/stage63scope | tar -C "$tree" -xf -
  (cd "$tree" && rustfmt --check --edition 2021 src/project.rs &&
    cargo test --locked --all-targets --offline -j 6 &&
    cargo clippy --locked --all-targets --offline -j 4 -- -D warnings) || exit 1
done
```

正式采集需另行安排两个连续窗口，CPU 10 和 12，避免并行编译及其他计时。采集器先保存启动检查。用 `--check` 只做控制回复，对新目录使用 `--out` 会再次执行相同的控制检查，然后开始计时。原 87c 入口仍要求 87b 十进制转换试验程序，87d 按预登记显式传入自己的整套程序身份。

```sh
python3 -m experiments.stage87cold "$work/new" "$base" "$llvm" --out "$work/windows"
python3 -m experiments.stage87cold.report "$work/windows"
```
