# 86e　两种常驻复用能否一起使用

## 计时前登记

[86d](../../docs/stage-86d.md)和 [87d 第二版](../../docs/stage-87d.md)的程序分别达到原来的双窗判据。下一步需要在同一程序中复核。完整相同的快照走快速路径，修改工程时再按实际导入的定义复用受预算限制的摘要。库绑定与部分参数覆盖仍可使用增量构建。保留十进制解码，与 87b 相比仅按 rustfmt 调整换行和尾逗号。独立于 88d，不含网表生成或核验实验。

- 从 `4332b874` 生成全新源码，仅应用 [session.patch](session.patch)。三份修改文件分别与已验过的项目合并、86d 的查环、87d 的字值转换核对。重复构建应有相同的静态二进制。先做 Rust 格式、Clippy、默认测试、可选 LLVM ORC、第五阶段和额外嵌套宽度检查。静态包不需要 LLVM。
- 沿用[构造与峰值](../stage86bounded/README.md)和[回放反例](../stage87cold/README.md)。原错锁及撤销、三类共 15 项宽图、两套系统连续两轮的标记都要相同。再查累计预算和不完整子树的 27 步。原 RC2、无插桩版和计数版的回复必须一致。
- 使用与 86d 相同的全部 11 步和 A、R、B 交错，两窗分别固定 CPU 10、12，各 102 轮。沿用 86c 的[双窗判据](../stage86reuse/README.md)，24 项有效修改、全部首错和修复 P95 与峰值逐项审查。在一分钟负载低于 12 且没有本项目其他编译或正式采集时启动。保留全部样本。另由 87e 以这份同一程序执行混合重放，原停止线分别判断。两组不互相折抵。只在两组均通过时推荐扩大到开发版实用验证，不承诺冷建、其他工程或发行性能。

## 从仓库根构建

需要与原 [RC2](../stage83build/) 相同的 Linux x86-64、Rust 1.99、离线 Cargo 依赖、完整 Git 历史和 Python 3.14。使用普通用户新目录。保留两个独立目录，避免复用原发行程序和临时产物。

```sh
python3 -m experiments.stage86session.build target/session-first
python3 -m experiments.stage86session.build target/session-repeat
cmp target/session-first/build.json target/session-repeat/build.json
trial=target/session-first/target/x86_64-unknown-linux-gnu/release/xdl
cmp "$trial" target/session-repeat/target/x86_64-unknown-linux-gnu/release/xdl
python3 -m experiments.stage5 --compiler "$trial" --json target/session-stage5.json
python3 -m experiments.stage5.check_extra --compiler "$trial"
```

构建目录不含 Rust 测试。回归时在独立的 `4332b874` 源码里用 `patch --batch --fuzz=0 -p1` 读入本目录的 `session.patch`。执行 `cargo fmt --all --check`、`cargo clippy --locked --offline --all-targets -- -D warnings` 和 `cargo test --locked --offline --all-targets`。带 LLVM 21 的主机另跑同一测试加 `--features llvm-orc`，不要向该构建传入静态链接参数。

## 功能和时间

```sh
rc=target/p83build/one/dist/kit/xdl
python3 -m experiments.stage86session.check --compiler "$rc" --work target/session-first --out target/session-check
python3 -m experiments.stage86session --compiler "$rc" --work target/session-first --out target/session-pairs
python3 -m experiments.stage86session --check target/session-pairs
```

按[混合请求](../stage87paired/README.md)另测仿真和绑定切换，两个计时过程不得重叠。原始归档离线复算用 `python3 -m experiments.stage86session.check`、`python3 -m experiments.stage86session --check`。不要根据测量结果改写原始样本。

完整测量前再检查一分钟负载，使用原调度组和逻辑 CPU。解释器和 ORC 的 Rust 功能回归分别使用默认与可选特性编译。双窗只用无插桩、无 LLVM 的静态程序。离线测试另用 `python3 -m unittest discover -s experiments/stage86session -t .`。

## 首错补充定位

`e7d3f871` 的 24 项有效修改通过。另见 N4b 两窗首错中位比为 1.0387、1.0259，高于同版波动 1.0331、1.0204。仅对这项观察另做定位。保留原始两窗，不能用追加采集替换。预先固定同一合并源码的插桩版，仍从初始构建开始，在两核各执行 102 次原样 11 步。测完全相同快照的比较时间、访问文件数、在判错前实际转入的摘要数量及其时间。仅解释为何错误路径可能多做工作。命中后拷贝 Build、文件读取、原有构建或进程调度不在该分段内，不能从新采样扣减推断未测补丁的收益。
