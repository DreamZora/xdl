# 把 connect 写在端点所属的时钟域

多时钟实例只需声明一次。接线按端口实际使用的时钟域组织。[批量传输](../examples/std/transport.xum)的 `path` 在发送域声明，输入在发送域连接，输出在接收域连接：

```xumi
sync tx {
    inst make = stream.gather[T = Item, N = N](clk = clk_src, rst = rst)
    inst path = stream.crossing[T = Batch, D = D](
        clk_src = clk_src, clk_dst = clk_dst, rst = rst)
    connect src -> make.src
    connect make.dst -> path.src
}
sync rx {
    inst split = stream.scatter[T = Item, N = N](clk = clk_dst, rst = rst)
    connect path.dst -> split.src
    connect split.dst -> dst
}
```

`path.dst` 的数据和有效位都送往 `split.src`；就绪位沿反方向返回。三根线都在 `rx`。跨域由 `path` 内的异步 FIFO 实现；`connect` 不生成同步器、不增加状态或延迟。若两个端点实际属于不同域，移动语句不能解决问题。

## 修正误判与旧写法

旧编译器只查实例声明块。在此例中，逐脚绑定可用，整组连接却报 `E_CDC`。相反，若两个多时钟实例都声明在 `tx`，把两个 `rx` 端口的连接误写在 `tx` 反而可能通过。

修复 `5ce6abcc` 在展开连接前解析子模块时钟、沿和复位到父模块域的绑定。形参域名可与父级不同。同一映射用于整组连接和普通引脚，两个方向各自保留接线处的源位置。组合实例和单域实例仍属于声明块。

把上例的 `connect path.dst -> split.src` 移到 `sync tx` 会报 `E_CDC: path.dst belongs to rx, accessed from tx`。旧工程遇到此错误时，把整条连接移入两端共同所属的 `sync rx`，不用改动实例和引脚顺序。已有逐脚绑定也可以保留，但换用整组连接时须同时去掉两个实例上的三处手写绑定，避免重复驱动。

## 复跑

```sh
cargo test --locked --test interface_connect --test interface_payloads \
  --test multiclock_hierarchy --test async_hierarchy
cargo build --locked --release --bin xumi
target/release/xumi examples/std/transport.xum --library-root stdlib \
  --events examples/std/transport.jsonl
```

[回归](../tests/interface_connect.rs)将两个上升沿、下降沿双域实例串联。两种声明顺序各测试 16 种数据和反压组合，另检查错放整条连接、单域和组合实例越域。用 `0dd2922b` 的试用库及上述批量传输输入，在隔离环境中通过 58 个事件、错域拒绝与恢复。逐脚绑定和整组连接关闭来源注释后，SV、Verilog、RTLIL 和直接门图四份输出分别逐字节相同。
