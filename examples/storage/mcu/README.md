# MCU 启动 ROM 与工作 RAM

从仓库根目录回放两组各 11 拍的测试，或单独查看 RAM 的逐拍结果：

```sh
xumi project examples/storage/mcu/xumi.toml --matrix
xumi examples/storage/mcu/ScratchRam.xum --image DATA=examples/storage/mcu/scratch.hex --sim examples/storage/mcu/scratch.jsonl
```

每行镜像存一个 32 位字。两块存储各 256 字，`INDEX_BITS` 和页号在编译期计算。

- [BootRom](BootRom.xum)：`0x80000000…0x800003ff`。[镜像](boot.hex) 来自 [RV32I 轮询程序](../../../experiments/mcu/poll.S)（`FULL=1`、`IO_PAGE=1`），尾部补零。写请求返回错误，首字仍为 `0x00001437`。
- [ScratchRam](ScratchRam.xum)：`0x80000400…0x800007ff`。[镜像](scratch.hex) 首字为 `0x6f4a2500`。写入 `0xaabbccdd` 时，`wstrb=5` 只更新字节 0 和 2，第 4 拍读回 `0x6fbb25dd`。

每拍只发一个读请求，或同时送达写地址与数据。请求在上升沿采样，响应在沿后有效，主机须始终准备好接收。越界或未按 4 字节对齐的访问返回错误码 2。复位清响应但保留存储内容；此时可拉高 `scan`，用 `scan_addr` 按字索引从 `probe` 读回。
