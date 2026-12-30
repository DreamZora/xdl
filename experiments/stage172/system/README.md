# 双探头：从权限检查到整组交付

[独立判据](plan.md)给出主机和地址，以及握手、复位和延迟。原版每次在独立采集时钟域同时锁住两个 8 位读数，头字节包含探头编号和 7 位请求标签，每组第二字节为尾。用 [red](red.toml) 或 [blue](blue.toml) 选访问规则。以下从仓库根运行。

```sh
set -eu
x=target/release/xdl
d=experiments/stage172/system
out=$(mktemp -d)
set -- --library-root experiments/stage167/lib --lib "$d/original/burst.xdl" --lib "$d/hand/replies.xdl"
"$x" expand "$d/sampler.xdl.in" --config "$d/red.toml" -o "$out/sampler.xdl" "$@"
"$x" wiring check "$d/probes.json" "$out/sampler.xdl" "$@"
"$x" "$out/sampler.xdl" "$@" --emit sv -o "$out/sampler.sv"
```

[下游](receiver/README.md)在 [station.sv](station.sv) 中接收 `active, take, tail, payload` 四根线。手写回程只用两位控制状态：没有交尾时锁住当前选择，交尾时轮转。
