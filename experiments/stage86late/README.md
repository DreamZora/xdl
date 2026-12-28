# 86c　失败后再改父接线

只验功能和实际构造次数。复用 [43 步工程](../stage86edges/)的两份 Layer 特化、显式库和组合读 ROM。RC2 和[第三版](../stage86import/import.patch)各用原静态程序、同源计数程序跑一条连续序列，逐步核对四份常驻回复原文。另用静态程序在空目录冷建，每一步核对产物、轨迹、诊断及四个复用字段。调试标记中 `+` 为一次实际构造，`?` 为建当前图并检查。

先建基准并重放。每组故障后都恢复基准，增加父端口 echo 并接到 first.q，再撤销。修复回复应与故障前基准重放逐字节相同。故障分四组。

| 故障 | 出错前有无当层检查 | 修复后增端口预期构造数，RC2 / 第三版 |
| --- | --- | --- |
| 错误子端口 | 无 | 5 / 0 |
| 两路都用直连特化 | 有 | 5 / 5 |
| 只在叶节点设冲突时钟 | 无 | 5 / 5 |
| 同时增父端口和设冲突时钟 | 有 | 5 / 5 |

预期四组修复均复用全部定义和执行计划，无新构造。第三版在查环前或遍历正常结束时取走旧表。若此后失败，该表不会随旧硬件一起恢复。下一次增加父端口时会重新构造。每次增端口与撤销均应检查 Top。

最后把 K=1 的 Layer 提为顶层，再切回 Top。第三版应仅保留原键不变的 Gate，回到 Top 时重新构造四份。再把 K=2 的 Layer 提为顶层，保持顶层名不变改 K=1，最后回到 Top，应重算全部五份。分别核对直连和旧值采样。原版回到 Top 时均重算五份。所有阶段均核对具体符号及顺序，不计时，不据此判断是否应合入。

## 从仓库根复测

沿用[原构建环境](../stage86reuse/README.md#从仓库根复测)。离线检查只需要 Python、当前仓库中的工具与归档。

```sh
taskset -c 3-5 python3 -B -m experiments.stage86late
taskset -c 3-5 python3 -B -m unittest discover -s experiments/stage86late -t .
```

实跑需要 RC2 交付程序、[第三版静态程序](../stage86import/README.md)和带标记的原版及第三版调试程序。已有计数工作区可这样复用。

```sh
rc=target/p83build/one/dist/kit/xdl
trial=target/p86reuse/import/target/x86_64-unknown-linux-gnu/release/xdl
taskset -c 3-5 python3 -B -m experiments.stage86late --rc2 "$rc" --candidate "$trial" \
  --original target/p86reuse/countA/target/debug/xdl \
  --imported target/p86reuse/recount/imported/target/debug/xdl
```

去掉最后两个参数会用 [compile_probe](../stage86reuse/count.py) 从 `4332b874` 在临时目录重建两份计数程序，需要 Git 历史、patch 和同一套 Cargo 离线环境。保留调试程序相对各自源码根的 `target/debug/xdl` 路径。调试信息可包含临时路径，复跑只允许这两份程序的二进制摘要不同，仍检查三份相关源码连同插桩的摘要。两份静态程序都须与冻结摘要相符。

默认实跑与[已有归档](responses.json.gz)比较。加 `--out target/late.json.gz` 可另存到新文件。归档按原始回复的 SHA-256 去重，保留完整 V1 正文、各步冷热回复索引、请求与输入指纹、两套标记序列及四个程序摘要。成功时分别验证冷热复用字段，再对照其余字段。父工程的产物摘要和拒绝诊断另与[原回归](../stage86edges/results.json)比较。结果见[复核记录](../../docs/stage-86late.md)。
