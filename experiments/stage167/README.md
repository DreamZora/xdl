# 只给第三个寄存器窗口换钟

把[三窗表](../stage166/three.toml)末项的 `DOMAIN` 从 0 改成 1，得到 [cross.toml](cross.toml)。该三窗工程的首两窗固定直连，只有最后一窗可以选独立域。主机 0 仍不能访问第三窗。第三窗用[远端目标](remote.xum)和[单项邮箱](lib/io/mailbox.xum)往返。以下命令只用 `xumi`。从仓库根运行：

```sh
set -eu
x=target/release/xumi
d=experiments/stage167
out=$(mktemp -d)
"$x" regmap experiments/stage123/panel.toml --out "$out/banks"
set -- --lib "$out/banks/panel.xum" --library-root experiments/stage151/fabric/lib \
    --library-root experiments/stage97/protocols/axi_lite/lib \
    --lib "$d/remote.xum" --library-root "$d/lib"
"$x" expand experiments/stage166/fabric.xum.in --config "$d/cross.toml" -o "$out/fabric.xum" "$@"
"$x" expand experiments/stage166/windows.h.in --config "$d/cross.toml" -o "$out/windows.h"
"$x" "$out/fabric.xum" "$@" --emit sv -o "$out/fabric.sv"
"$x" "$out/fabric.xum" "$@" --events "$d/short.jsonl"
"$x" memory "$out/fabric.xum" "$@" --check "$d/ports.json"
"$x" "$out/fabric.xum" "$@" --timing "$d/bus_fast.xumt" --timing "$d/pins.xumt" --emit timing
```

[短测](short.jsonl)仅核对功能，用 `clk:s2_clk=5:2` 的周期比。第一行设置时钟初值，之后检查 61 个事件。两读在 t=5 同收，主机 0 在 t=20 收到 49；主机 1 的第三窗请求在 t=15 投递，t=22 执行，t=40 回到主侧，t=45 收到 51。

[时钟和引脚预算](pins.xumt)采用假定的输入与输出窗口。选 [bus_fast](bus_fast.xumt) 时总线与目标分别为 50 和 20 MHz，换 [device_fast](device_fast.xumt) 则互换。查看 `unconstrained_io` 与 `unconstrained_clocks`，不能只看退出状态。L0 不检查物理时序。

## 逐笔核对

- `clk` 域：先分别接收 AXI4-Lite 请求。仅在 `s2_dispatched` 为 1 的沿向第三窗投递一次，`s2_waiting` 保留至 `s2_returning` 响应进入主侧。主机实际收件另查 R 或 B 握手。
- `s2_clk` 域：`s2_req & s2_ready` 的上升沿执行寄存器访问，同时将读清前的旧值和错误位存入应答邮箱。被禁止或未映射的操作在主侧结束。其余 `s2_*` 引脚除上条三个观察口外均属于这个域。
- **复位必须协调。** 在 `rst` 和 `s2_rst` 同时有效期间，让两个域分别见到至少一个有效沿，然后才允许撤销。域停钟就延长复位至恢复，不支持单侧复位。复位沿不核销握手。独立账本保留已投递但未收到本地完成的事务为未决，即使测试台能看到对端是否执行，主侧也不能自动重试。

`io.handoff.mailbox` 只接受一项，在发送端用发送相位与已同步的确认相位区分空闲和占用。写入后保持整字，到接收端看见相位改变后才用 `read_disjoint` 读取。接收握手才切换确认相位。两个方向各有两条两级单比特同步链，不把数据总线逐位同步。第三窗请求 73 位（所有者、方向、地址、保护、写数据和字节掩码），应答 33 位（错误、读数据）。

## 独立复测

宿主需要 Linux bubblewrap、Python 3.10+、Icarus 12 和 Yosys 0.52。用普通版及静态 ORC 版解包程序执行；省略 `--jit` 不验 ORC，`--simulation-only` 跳过外部 RTL、网表回放。试验从[独立合同](plan.md)生成事件，不按实际响应改写激励。

```sh
python3 -B -m experiments.stage167.check "$x" --jit "$jit"
```
