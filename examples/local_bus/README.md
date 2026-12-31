# 单笔在途的本地总线

从仓库根运行。清单显式绑定 `LocalDevice` 和 [22 拍输入与预期](short.jsonl)。

```sh
d=examples/local_bus
xumi project "$d/xumi.toml"
xumi "$d/LocalBus.xum" --lib "$d/LocalDevice.xum" --sim "$d/short.jsonl"
```

`LocalDevice` 把 32 位字看成四个小端字节，用同一组选通位合并写入、屏蔽读出。
`LocalBus` 仅在请求握手时锁存整个 `Reply`，背压不重复触发副作用。

- 写入 `0xa1b2c3d4` 后在 `0x1001` 写 `0xff`，从 `0x1002` 读半字得到 `0xa1b20000`。
- 整字读 `0x1004` 返回 `0xa1b2ffd4`，同一沿 `image` 清零，`effects` 增到 3。
- 对 `0x1004` 写入或读未映射地址都报错，`effects` 保持 3。
