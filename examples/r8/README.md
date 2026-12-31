# R8：从 RV32 启动到串口输出

从仓库根运行[完整工程](system.toml)。两份[固件镜像](firmware.md)已随例提供，只需 `xumi`：

```sh
x=target/release/xumi
p=examples/r8/system.toml
"$x" project "$p" --events
"$x" project "$p" --events --emit sv > target/R8Top.sv
```

[引脚回放](boot.jsonl)每行对应 20 ns。25 MHz 系统时钟和 12.5 MHz 串行时钟下，共检查 12,485 个时刻。

| 行号 | 预期行为 |
| --- | --- |
| 258～259 | 看门狗请求重启，持续一个系统周期。 |
| 430～461 | GPIO 驱动高电平，随后释放。 |
| 9386、10386、11386 | UART 三帧的起始位，依次发送 `52 38 0a`（`R8\n`）。 |
| 9578 | 固件置位 `done`，此时第一帧还没有发完。 |

[串口](SerialTx.xum)每位占 25 个串行周期，即 500 kbaud、100 行。每帧依次为低起始位、低位在先的 8 个数据位和高停止位。最后还要检查一位空闲高电平。`fault` 全程为零。

## 从源码跟踪一次 DMA 交接

1. [CPU](core/PipeCore32.xum) 复用 [RV32](../rv32) 的译码、立即数、运算和访存对齐逻辑。[缓存](cache/WordCache.xum)先写回脏行，再把启动命令送到 [SystemPage](SystemPage.xum)。
2. [DMA](bus/DmaCopy.xum) 复用 [DmaPlan](../dma/DmaPlan.xum) 分块，向[共享 RAM](bus/SharedRam.xum) 写入 253 字节。最后一拍只写低字节。CPU 接收中断并确认完成后，缓存使旧副本失效。
3. [R8Top](R8Top.xum) 用四项异步 FIFO 将字节交给串行域。两个域各自异步复位、同步释放。看门狗只在系统域同步重启，已写入的 RAM 内容和复位原因保留。

[板级封装](board/board.sv)和[引脚约束](board/board.lpf)供 ULX3S 使用。[时钟约束](board/board.xumt)描述目标周期；历史布线结果对应[原版工程](../../docs/stage-r8-board.md)。

## 单独检查板级 I/O

```sh
"$x" project examples/r8/xumi.toml --events
```

[BoardIo](BoardIo.xum) 接受整字写。`0x2010` 发送一个字节，`0x2014` 控制 GPIO，`0x2018` 喂狗，`0x201c` 记录固件结果。[短测](mmio.jsonl)将超时缩到 3 拍；第 23 行在到期沿写入 `0xa5`，刷新优先。第 29 行非法写不能阻止到期，`reboot` 拉高一拍。
