# 缓冲完整游程

[BufferedRle](BufferedRle.xum) 把 [Rle](../rle/) 的每条记录打包为一个 `Run` 写入 [FIFO](../storage/fifo.xum)。`$packed_width(Run)` 推导出 17 位：帧尾 1 位、长度 8 位、字节 8 位。读出后用字段名取值。

从仓库根运行：

```sh
xumi project examples/rle_fifo/xumi.toml
xumi project examples/rle_fifo/xumi.toml --emit sv
```

队列深度 `D` 默认是 3。空队列没有旁路：[逐拍预期](short.jsonl)中第 4 拍收到 `B`，封住前面的 `AA`，第 5 拍沿后才能在队首看到 `(A,2,0)`。第 13 拍同步复位取消受阻的 `C`，不会交付旧数据。
