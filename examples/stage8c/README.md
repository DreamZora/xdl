# 两个时钟域：独立推进与异步队列

[Relay](Relay.xdl) 用[异步 FIFO](../storage/async_fifo.xdl)把源上升沿发出的字节交给目的下降沿接收。[Twins](Twins.xdl) 使用同一对[发送](Producer.xdl)、[接收](Consumer.xdl)模块，但从外部直接向接收域供数，两域互不传递数据。

从仓库根执行。矩阵验证两个工程共 64 个事件，单选配置后可直接导出 SV。

```sh
x=target/release/xdl
d=examples/stage8c
"$x" project "$d/xdl.toml" --events --matrix
"$x" project "$d/xdl.toml" --events --config relay --emit sv
"$x" wiring check "$d/wiring.json" "$d/Relay.xdl" \
    --lib "$d/Producer.xdl" --lib "$d/Consumer.xdl" --lib examples/storage/async_fifo.xdl
```

- [队列传输](relay.jsonl)：低有效复位异步断言、按域同步释放。目的端停钟时写满 4 项，第 18 行 `ready_in` 变为 0。第 33 行两个有效沿同时到达，写入 5、取走 4。第 40 行累计值达到 15，第 45 行复位丢弃尚未送达的 6。
- [独立推进](twins.jsonl)：第 14 行同时推进两域，接收端按 8 位回绕，`250 + 7` 得到 1，父级 `previous` 仍为 250。
- [接线检查](wiring.json)：若把队列输入从 `source.value` 换成同宽的 `prev_word`，仍能编译，但会在 `Relay.queue.data_in` 拒绝这条错接。
