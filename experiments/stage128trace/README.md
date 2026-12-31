# 从首差查回接线，再验证草稿

[同宽交换题](assist/README.md)只需一个 `xumi`。原电路把两个四位输出接反；用独立的逐拍预期比较原版、只修好一半的草稿和完整修正版。命令与报告字段见[使用说明](../../docs/stage-128-trace.md)。

从仓库根复测：

```sh
cargo build --release --locked
cargo test --locked --test trace_cli --test assist_cli
sh experiments/stage128trace/recheck.sh target/release/xumi
```

[隔离复测](recheck.sh)的宿主需要 Linux x86-64、可用的 `bwrap`、`jq` 和常规 shell 工具。每次调用都清空环境、隔离网络，只挂载指定程序、系统加载器与运行库、临时工程目录。独立重放时临时目录中仅有故障包。没有 Python、脚本执行器、仓库或 EDA 工具挂入。脚本同时核对：

- 原生 `--sim` 首差、错误位筛选、[配对通道](../round4/repair/sources/Pair.xum)上跨层次的沿前/沿后路径、改动叶文件后拒绝旧映射及恢复。
- 每个观测点与每一位的修复、保留和新增差异，断开原工程后的离线重放，拒绝过期基线和故障包。
- [双钟电平同步器](../../examples/clocks/level.xum)的同时沿、停钟期间的复位和释放；[ROM 清单](../../examples/storage/xumi.toml)的镜像来源、锁失配与恢复。

## 开发机上的旧题对照

下面的可选检查仅用于维护迁移用例。宿主用 Python 3.10+ 复用第 27、32 阶段的独立输入模型，旧图查询只作对照。用户直接运行原生命令，不经过这个检查器。

```sh
python3 -B -m experiments.stage128trace.compare target/release/xumi
```

[对照程序](compare.py)分别核对四题的全部输出和首次差异上的默认查询 JSON，另查 `Relay` 第 65 个事件沿前、沿后属于不同更新沿，以及没有时刻依据的 RAM 数据路径。预期错误数来自这批公开故障，不能当作其他输入的覆盖率。
