# 独立回放映射后的引脚和写入

从仓库根运行。需要 Linux x86-64、Bash、bubblewrap、jq、标准 GNU 文件工具、Yosys 0.52 和 Icarus 12.0。构建与验收用的宿主工具不属于 [`xumi replay` 的运行依赖](../../docs/stage-135-replay.md)。

```sh
cargo build --locked --release --bin xumi
export XUMI_YOSYS="$(command -v yosys)" XUMI_IVERILOG="$(command -v iverilog)" XUMI_VVP="$(command -v vvp)"
bash experiments/stage135replay/check.sh target/release/xumi "$XUMI_YOSYS" "$XUMI_IVERILOG" "$XUMI_VVP"
cargo test --locked --test native_replay --test native_replay_writes -- --include-ignored
```

脚本第 5 个参数可指定 Icarus 的 `ivl` 目录，默认在 `iverilog` 所在目录的 `../lib/x86_64-linux-gnu/ivl`。隔离环境清空变量、断网，只挂载临时工程、候选程序、所选工具及其运行文件。外部程序使用相同的项目副本，不挂载 Python、源码仓库和缓存。

[隔离脚本](check.sh)先重新绑定 [Tagged](../../examples/stage58/Tagged.xum) 并生成扁平网表。按[独立预期](events.jsonl)核对 10 个事件及 7 对端点，分别注入陈旧凭据、错误预期、篡改模型、增加未用引脚、双通道同时调换及复位编码反转，恢复原文件后重新回放。最后用[掩码记录](writes.json)检查两片写入、缺片及恢复。实际块 RAM 的写沿采集见[联合复测](../stage135mapping/check.sh)。

Rust 集成测试另查 65 位双钟网表的同时沿、重叠端点、越宽与竞争激励，以及整字、掩码、合并写入和缺失采样。双钟测试需要显式工具路径，故用 `--include-ignored`。
