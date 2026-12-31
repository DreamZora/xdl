# 第 23 阶段的时序展开容量

## 运行前约定

接续[第 16 阶段](stage-16-timing.md)，以 `fe1fd44` 默认 release 为基线。只改变层次时序展开，保护不变。沿用[同一 N4b 生成器与源码枚举](../experiments/timing_scale/__init__.py)，10 ns 主钟等价改为 100 MHz。1,007 套的 65,518 条子路径应按序报告 43,364 个引脚。1,008 套仍应在 `ConvDma.xum:64:14` 的 `Fabric.p62.p15.dma.engine` 报 `E_LIMIT`，此时计入第 65,537 条路径和第 2,491,349 个路径名字节。比较完整诊断，失败不发布快照，切回须复用原结果。

拟省去确定超限时注定丢弃的逐实例分配。仅在没有子级约束且每子定义最多一个域时，路径数和字节数足以确定首错。用早于路径超限的引脚超限、外置冲突和模块内要求验证回退。无约束的大图仍可跳过时序展开。保留四项上限，拒绝不计容量成功。

用 V1 交错测冷暖改钟、超限与恢复，报告 P50/P95 和编译器峰值，分开验收整份报告。每进程 3 GiB 地址空间。复核入口为 `cargo test --locked --release --test timing_preflight --test timing_scale -- --include-ignored --test-threads=1` 和 `python3 -m experiments.stage23timing --baseline target/p20/baseline --compiler target/p20/default/release/xumi --json target/timing23.json`，需要 Linux 和 Python 3.10+。

## 判据和边界

[原版两轮短测](../experiments/stage23timing/baseline.json)复现了同一首错。旧版直到遇到第一条超限路径才知道整份报告不能交付，这时已有四万多份绑定需要丢弃。保留规模上限，把可确定的拒绝前移。

[实现](../src/timing/hierarchy/budget.rs)按已有定义顺序从叶子开始合计每个特化的后代路径数及相对字节数。设子模块有 n 条后代路径，共 b 个相对名字节，本次调用前缀长 p，包含点号和调用名。这次调用共增加 `n + 1` 条路径和 `b + (n + 1) × p` 个字节。计数饱和时只使用“大于预算”这一结论。按声明顺序跳过完全容纳得下的子树，遇到第一棵放不下的子树就计入调用本身并迭代下降。失败的那次调用与普通遍历共用同一项计数和报错代码。

只有当顶层约束都已检查、没有外部子约束、所有子模块都没有内联检查且每个子定义至多一个域时才允许这样处理。此时每条路径至多贡献一个已约束引脚，路径保护不晚于引脚保护。其他工程仍按原顺序逐项展开。定义数大于 65,536 时也保留原路径，限制临时表规模。通过预检仍需逐实例生成全部绑定。完全无约束工程保留快速返回。

[反例](../tests/timing_preflight.rs)用 16 层树比较快速拒绝与强制逐实例展开。分别让路径数或名称字节先超限，核对完整错误文本、文件、位置和实例。双域树在路径超限前拒绝第 65,537 个引脚。其余反例让顶层冲突、外置要求和子模块内要求优先报错。70 层共享树检查饱和及无约束入口。隔离版本的上述四项、[原有引脚与恢复](../tests/timing_scale.rs)三项、路径与字节及子约束边界一项、层次和多时钟十五项均通过。工作树合并构建另复测前七项。

## 可复核输入

[测量脚本](../experiments/stage23timing/__main__.py)使用第 16 阶段的 V1 负载、独立源码清单和整表判据。初次绑定后，等价交替改钟、把顶层改为 1,008 套、撤回到 1,007 套。每轮轮换三个程序及冷暖顺序。冷进程含启动，常驻进程保留最近一次成功构建。测量从重写顶层与板级文件到解码 V1 回应，不含进程退出、采集内存及报告校验。恢复时确认常驻未重建硬件且未重绑。最后另对照冷暖全报告，不把输出传输计入检查时间。

基线 `fe1fd44` 的原程序与独立重建程序摘要分别以 `f163f4f81ec4`、`f973055467e1` 开头，文件长度相同，二进制不同。以重建环境只覆盖提交 `592065f` 两个时序源文件得到候选 `ecf38d55561a`。使用 Linux x86-64、Ryzen 9 7945HX、逻辑 CPU 19、Rust 1.93.1 和 Python 3.14.4，存在并行编译与硬件验证。正式样本只计入带临时表上限的最终实现。

[逻辑库核对](../experiments/stage23timing/library.py)单独使用带 20b 的程序。把除顶层以外的所有模块放入 `systems.n4b`，只导出 Bank15 和 Bank16，顶层用 `import systems.n4b as Banks`，清单没有旧式全局模块。检查 43,364 个引脚逐项保留逻辑键身份，比较改动前后、冷构建及恢复的完整报告和拒绝诊断。[实测](../experiments/stage23timing/library.json)两版报告摘要均为 `30f49ebf237e` 开头，拒绝与原全局模块入口完全一致。这一组只作集成功能验证。

## 结果

[101 轮逐项记录](../experiments/stage23timing/results.json)每个样本依次保存耗时 ns 和编译器进程 `VmHWM` KiB。表中 P50 / P95 为升序第 51 和第 96 项，单位 ms。最后一列为三组最大值，单位 MiB。常驻进程累计峰值包括之前的成功绑定，不能解释成一次拒绝的净占用。

| 请求 | 基线 | 独立重建 | 候选 | 三组峰值 |
| --- | ---: | ---: | ---: | ---: |
| 冷改钟 | 77.26 / 181.30 | 71.96 / 167.81 | 74.24 / 165.37 | 30.79 / 30.79 / 30.79 |
| 冷拒绝 | 79.02 / 146.05 | 86.64 / 174.19 | 29.05 / 55.19 | 29.70 / 29.69 / 11.96 |
| 冷恢复 | 91.10 / 192.09 | 82.29 / 162.66 | 84.26 / 165.51 | 30.79 / 30.79 / 30.79 |
| 暖改钟 | 45.95 / 99.71 | 44.09 / 96.58 | 47.08 / 102.72 | 50.76 / 50.75 / 48.97 |
| 暖拒绝 | 48.56 / 96.56 | 53.07 / 115.95 | 10.18 / 24.13 | 50.76 / 50.75 / 48.97 |
| 暖恢复 | 1.38 / 4.71 | 1.36 / 5.07 | 1.34 / 4.82 | 50.76 / 50.75 / 48.97 |

**保留拒绝预检。** 冷暖拒绝各 101 轮都快于同轮的两次基线。1,008 套仍在约定位置拒绝，全部诊断字段一致。1,007 套报告摘要仍为 `485c1e82b855` 开头。这是减少拒绝成本的改动，最大通过规模未增加，也没有 STA 或仿真结论。

成功绑定和恢复没有证实提速。暖改钟的两个分位数略高于两次基线。预检多做了一次按特化计数，但不再逐实例展开第二棵树。候选与两次基线逐轮相减的中位数为 +0.12 和 +1.17 ms，两次基线之间为 −1.46 ms。该组数据无法把额外计数成本与进程调度波动分离。未覆盖大量不同特化、缺乏共享的平坦大工程。

## 复测

从仓库根使用第 23 阶段的工作树和 Git 历史。临时目录重建原版后仅覆盖两个时序源文件。没有预存的原版时可用 `"$out/base"` 同时作为两个基线，程序摘要以本次产物为准。逻辑 CPU 19 不可用时换用一个允许的编号。

~~~sh
out=$(mktemp -d)
git archive fe1fd44 Cargo.toml Cargo.lock build.rs src examples tests | tar -x -C "$out"
cargo build --locked --release --bin xumi --manifest-path "$out/Cargo.toml" --target-dir "$out/target"
cp "$out/target/release/xumi" "$out/base"
git archive 592065f src/timing/hierarchy.rs src/timing/hierarchy/budget.rs | tar -x -C "$out"
touch "$out/src/timing/hierarchy.rs"
cargo build --locked --release --bin xumi --manifest-path "$out/Cargo.toml" --target-dir "$out/target"
taskset -c 19 python3 -m experiments.stage23timing --baseline target/p20/baseline \
  --repeat "$out/base" --compiler "$out/target/release/xumi" --json target/timing23.json
~~~

加 `--quick` 做两轮短测。合并版及离线证据另用以下入口。

~~~sh
cargo build --locked --release --bin xumi
python3 -m experiments.stage23timing.library --compiler target/release/xumi
cargo test --locked --release --test expansion_limits timing_sites_names_and_constraints -- --ignored
python3 -m unittest discover -s experiments/stage23timing -t .
python3 -m experiments.stage23timing --json experiments/stage23timing/results.json
~~~
