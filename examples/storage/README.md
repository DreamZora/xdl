# 存储与跨时钟传输

从仓库根目录用显式时钟回放。第一条跑四个配置，第二条按锁定镜像读 ROM。

```sh
xumi project examples/storage/buffers.toml --matrix --events
xumi project examples/storage/xumi.toml --locked --events
```

| 配置 | 在向量中观察什么 |
| --- | --- |
| [ram](ram.xum) | 地址 4 同拍读写，掩码只改低四位。先读出 0xAB，再读出 0xA6；复位清读口，不擦存储。 |
| [fifo](fifo.xum) | 深度 3，满时保持队首；下游恢复后，同一沿交付 10、接收 40，随后依次交付 20、30、40。 |
| [async_fifo](async_fifo.xum) | 发送端上升沿写入 0x5A，停发送时钟；接收端下降沿同步后可见，阻塞时保持。 |
| [event](event.xum) | 只传事件。源端发出一次请求，等待接收与确认跨回源域才恢复就绪。 |

[ROM](rom.xum) 是组合读：地址 0、1、2 对应 [镜像](rom.hex) 的三个字节，地址 3 读零。同步 RAM 与 FIFO 在首次复位沿前的未知输出在向量中写作 `null`。

[MCU 启动 ROM 与工作 RAM](mcu/README.md) 用同一组总线引脚演示地址译码、字节写入和复位扫描。
