# 只给第三个寄存器窗口换钟

把[三窗表](../stage166/three.toml)末项的 `DOMAIN` 从 0 改成 1，得到 [cross.toml](cross.toml)。主机 0 仍不能访问第三窗。原两窗直连，第三窗用[远端目标](remote.xdl)和[单项邮箱](lib/io/mailbox.xdl)往返。以下命令只用 `xdl`。从仓库根运行：

```sh
set -eu
x=target/release/xdl
d=experiments/stage167
out=$(mktemp -d)
"$x" regmap experiments/stage123/panel.toml --out "$out/banks"
set -- --lib "$out/banks/panel.xdl" --library-root experiments/stage151/fabric/lib \
    --library-root experiments/stage97/protocols/axi_lite/lib \
    --lib "$d/remote.xdl" --library-root "$d/lib"
"$x" expand experiments/stage166/fabric.xdl.in --config "$d/cross.toml" -o "$out/fabric.xdl" "$@"
"$x" expand experiments/stage166/windows.h.in --config "$d/cross.toml" -o "$out/windows.h"
"$x" "$out/fabric.xdl" "$@" --emit sv -o "$out/fabric.sv"
"$x" memory "$out/fabric.xdl" "$@"
```

## 逐笔核对

- `clk` 域：先分别接收 AXI4-Lite 请求。仅在 `s2_dispatched` 为 1 的沿向第三窗投递一次，`s2_waiting` 保留至 `s2_returning` 响应进入主侧。主机实际收件另查 R 或 B 握手。
- `s2_clk` 域：`s2_req & s2_ready` 的上升沿执行寄存器访问，同时将读清前的旧值和错误位存入应答邮箱。被禁止或未映射的操作在主侧结束。其余 `s2_*` 引脚除上条三个观察口外均属于这个域。
- **复位必须协调。** 在 `rst` 和 `s2_rst` 同时有效期间，让两个域分别见到至少一个有效沿，然后才允许撤销。域停钟就延长复位至恢复，不支持单侧复位。复位沿不核销握手。独立账本保留已投递但未收到本地完成的事务为未决，即使测试台能看到对端是否执行，主侧也不能自动重试。

`io.handoff.mailbox` 只接受一项，在发送端用发送相位与已同步的确认相位区分空闲和占用。写入后保持整字，到接收端看见相位改变后才用 `read_disjoint` 读取。接收握手才切换确认相位。两个方向各有两条两级单比特同步链，不把数据总线逐位同步。第三窗请求 73 位（所有者、方向、地址、保护、写数据和字节掩码），应答 33 位（错误、读数据）。
