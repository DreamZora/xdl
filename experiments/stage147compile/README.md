# ORC 编译开销：交错复测

测试基线为 `3f2e46a8`，对照修订从 `18f0c1b2` 起仅改变 LLVM 21 的内核编译。输入采用 [F74](../stage144/README.md) 的 N=64（400 拍）、[乘加](../stage143perf/README.md) 的 W=64、512（各 1,024 拍）和[双钟存储](../stage143memory/README.md)的 512 位独立时钟配置（220 个事件）。测试台为每个负载计算独立预期，不读编译器输出生成答案。保留两种位宽、两个采样入口；不改变硬件 IR、控制检查或结果编码。

每个窗口固定一个逻辑核，同一台机器交错运行两份独立的旧版文件及一份候选，12 轮遍历六种顺序。比较 CLI 到成功退出、常驻 V1 完整首次与第二次请求、峰值内存。隐式沿另看相同源码 `engine_reuse` 的初始化、IR 优化、本机编译、复用已打包输入的内核耗时和目标文件大小。所有回复须匹配全部观察值及引擎标识。换方案前先看能否缩短首次编译；热路径较两份基线几何均值的退化若两窗均超过 5% 且超出同版配对波动，用同一负载定位后再决定。

从仓库根运行。使用 Linux x86-64、Python 3.10+、`/proc`、`taskset`。两个构建目录中各有 `xumi` 和 `examples/engine_reuse`。复查上述旧版计时则在对应的旧修订中以原文件名和脚本重放。按[静态构建方法](../stage143perf/README.md#重放)分别在对应源码目录用同样参数构建，不并发计时。最后一行也可独立复核归档 CSV。

```sh
old=/path/to/baseline/target/static-orc/x86_64-unknown-linux-gnu/release
new=target/static-orc/x86_64-unknown-linux-gnu/release
taskset -c 18,20 python3 -m experiments.stage147compile target/compile.csv --builds "$old" "$new"
python3 -m experiments.stage147compile target/compile.csv
```

CSV 中 `a`、`r` 是两份旧版，`b` 是候选。原始时间单位 ns，`peak_kib` 是常驻进程两次请求后的 VmHWM，`object_bytes` 是目标文件字节数。`dual` 只测端到端路径，`engine_reuse` 不支持显式事件。配对变化取每轮候选相对同轮两份独立基线几何均值之比，再取中位数；同版差异取 r/a 的配对中位数。

12 轮的 P95 等于最慢一轮。双钟短请求另跑 102 轮同样的交错对照，P95 取第 97 小值。

```sh
taskset -c 18,20 python3 -m experiments.stage147compile target/dual.csv --builds "$old" "$new" --dual-tail
python3 -m experiments.stage147compile target/dual.csv
```

[结果与适用范围](../../docs/stage-147-compile.md)。旧程序的 `xumi` 和探针取相同修订；复现本次对照时用候选 `89380e3a` 目录下的测试台、工程和独立模型。
