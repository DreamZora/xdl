# 带背压的帧标签

`Tag` 把帧尾 `last` 和 W 位帧号打包，位宽由 `$packed_width(Tag)` 推导。
[标准库延迟线](../../stdlib/std/delay.xum)只在输出为空或下游取走数据时推进。
每接收一个帧尾，帧号才递增一次；复位清空在途标签。

```sh
xumi project examples/stage62flow/xumi.toml --matrix --events
```

- [默认两级](stall.jsonl)：第 7～10 行下游暂停，`tag=16` 保持。恢复后第 14 行输出帧号 1 的末项，`tag=17`。
- [五级、两位帧号](wrap.jsonl)：连续六帧的输出依次为 4、5、6、7、4、5。

两种标签位宽都超出 `delay` 的 `@verified` 声明范围，`N_UNVERIFIED_PARAMS` 为提示；上面的工程会分别核对全部输出。
