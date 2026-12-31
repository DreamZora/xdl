# 两个主机同时访问两个寄存器窗口

从仓库根运行。只需要开发版 `xumi`、已有寄存器表和两个显式库根。默认窗口分别是 `[0x1000,0x1020)` 和 `[0x4000,0x4020)`。示例中各自独立的两个读请求在第 4 拍同沿完成，返回 49 和 50，第 5 拍由两主同时接收。

```sh
x=target/release/xumi
f=experiments/stage151/fabric
out=$(mktemp -d)
"$x" regmap experiments/stage123/panel.toml --out "$out/banks"
"$x" "$f/two_windows.xum" --lib "$out/banks/panel.xum" \
  --library-root "$f/lib" --library-root experiments/stage97/protocols/axi_lite/lib \
  --sim "$f/short.jsonl"
```

- [客户端](lib/io/client.xum)复用第 97 阶段的 `io.axi_lite.inbox`，每主独立缓冲 AW、W、AR。投递后方向和负载固定到响应被接收。对每个窗口用**不含末地址的上界** `END_A`、`END_B` 指定完整的 32 字节窗口。两者须为不同的 32 的正倍数，最大值 2³²。窗口 0 可用上界 32 表示。
- [目标选择](lib/io/select_port.xum)在各目标独立轮转；等待期间保持同一请求。一次有效的 `req & ready` 只产生一个完成。寄存器端只看窗口内低五位，观察端仍有绝对字节地址。硬件置位和读清按[寄存器表合同](../../../docs/stage-131-regmap.md)执行。
- [账本](lib/io/ledger.xum)是可单独移除的旁路观察器。每主至多一笔已发射的目标操作；错误窗口完成、重复完成、尚未完成就再次发射、同时发射两窗口将锁存 `violation` 至同步复位。未映射请求在客户端直接回复，不进入账本。它不验证数据或猜测地址意图，另由[独立事务模型](oracle.py)逐拍核对。
- 只覆盖 32 位 AXI4-Lite 子集，AXI 一侧 2 个主机，本地一侧 2 个可独立等待的寄存器目标。没有多笔同向在途或 AXI 从机透传。保护位转发但不做权限过滤。地址未映射为 DECERR；非法本地偏移或写只读为 SLVERR。复位优先，沿前可能仍有旧响应。

全量复测需要 Python 3.10+ 标准库、Linux bubblewrap、Icarus 12 和 Yosys 0.52。加 `--simulation-only` 跳过外部硬件回放。若不验 ORC 可省略 `--jit`；该参数需要静态构建。复测按[预登记合同](plan.md)从两张寄存器表生成实际模块，更换基址，核验缺根、重叠、非对齐和五个硬件反例。详见[联合验收](../../../docs/stage-151.md)。

```sh
python3 -m experiments.stage151.fabric "$x" --jit "$jit"
```
