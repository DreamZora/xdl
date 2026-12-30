# 在只有 Verilog 工具的目录复验收到的 RTL

[采样历史](capture.xdl)把[公开的 Trial](../hdl_history/Trial.xdl)固定在 13 位、三级、标志在低位。断言只对这组参数成立，写在持有该配置的模块中。[字节中继](relay.xdl)串联两次[寄存器反序](reverse_byte.xdl)，输出应原样延迟两拍。

从仓库根运行。生产者只用一个 `xdl`。交付前先审阅[随包测试台](capture_tb.v)，它由调用方独立提供，不从生成的 RTL 推导期望。

```sh
d=experiments/stage170
x=target/release/xdl
out=$(mktemp -d)
"$x" export "$d/capture.xdl" --lib experiments/hdl_history/Trial.xdl \
    --format sv --out "$out/history" --example "$d/capture_tb.v" \
    --require low_tag --require cleared --require held
"$x" export "$d/relay.xdl" --lib "$d/reverse_byte.xdl" \
    --format v --out "$out/relay" --example "$d/relay_tb.v" --require round_trip
```

把整个 `history` 或 `relay` 目录交给接收方。以 Icarus 12 为例，接收方在收到的目录中执行：

```sh
set -eu
sha256sum -c SHA256SUMS
set -- -g2012 design.sv  # relay 改成 set -- -g2005 design.v
iverilog "$@" -tnull
iverilog "$@" -s tb -o sim example.v
vvp sim
iverilog "$@" -DXDL_CHECK -s tb -o observed checks.v example.v
vvp observed
```

历史短例应出现 `PASS 12`，中继应出现 `PASS 260`。不要只看退出码。打开旁路监测后，每行 `CHECK` 给出从 1 开始的沿号和按接线顺序排列的三位值（触发、实际判定、失败）。采样点在上升沿前。定义 `SHORT` 只跑两拍，输出正确但没有断言判定机会，不能计为断言通过。完整判据见[预登记](plan.md)。
