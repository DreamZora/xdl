# 第 129 阶段原生工具隔离复验

从仓库根运行。宿主需要 Linux x86-64、Python 3.11+、bubblewrap 和 Rust。进程复验另需 procfs、GNU time、readelf、ldd、Yosys 以及 Debian 布局的 Icarus（相对 `bin/iverilog` 的 `../lib/x86_64-linux-gnu/ivl`）。使用受信的本地工具路径。

```sh
cargo test --locked --test native_process --test native_ranges
xumi=target/debug/xumi
python3 -m experiments.stage129tools.ranges "$xumi"
python3 -m experiments.stage129tools.process "$xumi" \
  "$(command -v yosys)" "$(command -v iverilog)" "$(command -v vvp)"
```

- [取值域](../../docs/stage-129-ranges.md)：隔离程序从源码生成 IR，逐字段对照 30 份旧报告，另验补码工程的 5 项结果。超预算返回未知，提高到 64 个组合后检查全部输入和 16 次三位回绕。
- [外部进程](../../docs/stage-129-tools.md)：隔离程序生成加法器 RTL，驱动 Yosys 检查缺失和有效网表，驱动 Icarus 对照错误和正确的独立预期。另验超时恢复和带独立记录的信号终止。宿主单独用旧工具创建与重跑一条请求，核对记录双向兼容。

两项均用 `bwrap --unshare-all --clearenv`，不挂载 Python、仓库或缓存。隔离程序只拿到本次 `xumi`、输入、运行库和该操作选用的工具。Python 只在宿主组织验收。
