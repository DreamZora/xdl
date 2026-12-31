# 两槽游程编码

输入两帧 `AABB` 和 `B`，依次交付三条 `(字节, 长度, 帧尾)` 记录：`(A,2,0)`、`(B,2,1)`、`(B,1,1)`。即使字节相同，也不能跨帧合并。单段上限为 255 字节。

从仓库根运行：

```sh
xumi project examples/rle/xumi.toml
xumi examples/rle/Rle.xum --verify --sim examples/rle/stall.jsonl
```

- [逐拍预期](short.jsonl)按上升沿前的 `valid` 与 `ready` 判断交付。高电平同步复位优先，丢弃尚未交付的记录。
- [反压激励](stall.jsonl)让首段等待两拍，尾段继续合并。`verify` 检查有效记录非空，受阻时字节、长度和帧尾一起保持。

需要缓冲更多完整记录时，见[带 FIFO 的版本](../rle_fifo/)。
