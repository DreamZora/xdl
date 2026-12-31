# 从一帧 8N1 到两路轮询

从仓库根运行。输入在上升沿前 `valid_in & ready_in` 时入队。[发送器](UartTx.xum)从[两项 FIFO](../fifo2/next.xum)取字节，输出低电平起始位、低位优先的 8 个数据位和高电平停止位。

```sh
x=target/release/xumi
"$x" project examples/uart/xumi.toml --matrix
"$x" project examples/uart/xumi.toml --config single --emit sv
"$x" project examples/stage11/xumi.toml --emit timing
```

| 配置 | 每位拍数 | 观察 `tx` |
| --- | ---: | --- |
| [buffered](short.jsonl) | 3 | 第 30～32 拍是停止位，第 33 拍直接开始下一帧 |
| [single](single.jsonl) | 1 | 第 4～11 拍发送 `0xA3`：`1 1 0 0 0 1 0 1` |
| [HX1K 工程](../stage11/start.jsonl) | 25 | 第 5 拍复位清空队列，第 7～31 拍为新起始位，第 32 拍送出 `0xA3` 的最低位 1 |

[HX1K 工程](../stage11/xumi.toml)使用 [40 ns 主钟](../stage11/uart.xumt)，25 MHz 除以 25 得 1 Mbit/s。工程命令回放数字激励，并不运行布局布线。

## 两个输入同时等待

```sh
d=examples/round_robin
"$x" project "$d/xumi.toml"
"$x" wiring check "$d/wiring.json" "$d/RoundRobinTx.xum" \
    --lib "$d/Grant.xum" --lib examples/uart/UartTx.xum --lib examples/fifo2/next.xum
```

[仲裁器](../round_robin/Grant.xum)在下游阻塞时锁住当前选择。[轨迹](../round_robin/first.jsonl#L33)第 33 拍后才恢复接收，第 34 拍交付 A 的 3，随后选择 B 的 128。若把 `grant.data_a` 换接到同宽的 `b.data_out`，[接线检查](../round_robin/wiring.json)会指出实际与预期来源。
