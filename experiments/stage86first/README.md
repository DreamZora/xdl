# 86f　首错与常驻编辑

对照 [F59](../../docs/language-feedback.md#f59-首错前的重复快照检查) 复查两个额外步骤。普通源码修改若路径、模块名和命名范围都未变，首次快照比较直接给出新源码表。其余改动仍按全量索引的错误顺序处理。用过的定义按原顺序延迟转入摘要，到接线查环时或遍历成功后再做。计入访问较晚的兄弟，最后仍须等时序检查成功才提交。

## 计时前登记

- RC2 的两个独立进程 A、R 对照 [86f 静态程序](build.json) B，仍从 `4332b874` 单独应用 [first.patch](first.patch)。图检查和十进制输入保持 86e 原样。先在两份新目录重建，复查原有构造、错锁、用量、撤销及淘汰。另拆开索引与转入，按 86e、仅索引、仅延迟、合用四种组合记录构造事件，不用插桩报告提速。
- 沿用 [86e](../stage86session/README.md) 与 [86c](../stage86reuse/README.md) 全部 11 步、两个系统与原判据。逻辑 CPU 10、12 各 102 轮，六种顺序均衡，先编辑再跑 87f。启动前一分钟负载低于 12，没有本项目并行编译及其他正式计时。不能删除失败样本。24 项有效编辑的墙钟节省须越过原收益线，44 项 P95 和四组进程峰值均不能越过 10% 回退线。
- 额外检查 N4b 两窗首错的墙钟和 CPU 配对中位比，均须不高于各自同版噪声，才能认定未再观察到 F59 的同向回退。只有原判据 `faster` 也满足时才称为提速。首错、修复和两套系统结果分别列出。F59 判断不因其他请求更快而放宽。保留 [86e 原记录](../stage86session/results/)。
- [87f](../stage87follow/) 使用同一份 B，但长仿真、短反馈和内存另行判断。RC2 和开发版默认行为不变。

## 从仓库根复测

环境与 [86e](../stage86session/README.md#从仓库根构建) 一致。使用新的工作目录。

```sh
python3 -m experiments.stage86first.build target/first
python3 -m experiments.stage86first.build target/second
cmp target/{first,second}/build.json
cmp target/{first,second}/target/x86_64-unknown-linux-gnu/release/xdl
rc=target/p83build/one/dist/kit/xdl
python3 -m experiments.stage86first.check --compiler "$rc" --work target/first --out target/first-check
python3 -m experiments.stage86first --compiler "$rc" --work target/first --out target/first-time
python3 -m experiments.stage86first --check target/first-time
```

离线复算用 `python3 -m experiments.stage86first.check` 和 `python3 -m experiments.stage86first --check`。在完整 RC2 源码里应用同一补丁，执行 86e 的 Rust 测试、格式、Clippy、无默认特性编译及第五阶段命令。交错计时与硬件复测分开运行。

## 两部分改动的对照

`python3 -m experiments.stage86first.work` 复核四份调试程序共 184 次请求。重建用 `python3 -m experiments.stage86first.work --old target/session-first --new target/first --out target/first-probes`，旧目录由[上轮命令](../stage86session/README.md#从仓库根构建)创建。沿用解码与查环源码，只在源码索引结束、开始计算未变定义处拼合两种实现。记录实际进入全量索引、使用新表、命中、重用同一表和转入摘要的符号。对照全部完整回复摘要和成功时的转入次序，不从调试程序推断时间。

`python3 -m experiments.stage86first.report` 重新核对两窗原始记录，另算首错是否超过同版波动。离线测试用 `python3 -m unittest discover -s experiments/stage86first -t .`。原版 86e 的有效修改曾通过，但首错仍会被追加判据检出。
