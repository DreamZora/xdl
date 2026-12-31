# DMA 搬运一层 INT8 卷积

在仓库根运行 18 拍短测。错误基址会触发中断；确认后切换到第二个 2 KiB 槽，首个读地址为 `0x80004840`。忙时重复启动返回 `SLVERR`。

```sh
xumi project examples/n4b/xumi.toml
xumi project examples/n4b/xumi.toml --emit sv > conv_dma_loop.sv
```

[顶层](conv_dma_loop.xum)连接寄存器、DMA 和 [1024 字共享 RAM](../dma/SharedRam.xum)。[镜像](data.hex)从 `0x80004000` 开始，每槽包含 7×9×3 个像素字节和 5×3×3×3 个权重字节。将槽地址写入 `0x2004`，再向 `0x2000` 写 1 启动、写 2 确认完成或错误。

## 跑完整任务

以下命令使用第一个槽。[测试计划](task.toml)核对基址回读、两段写回的首尾字及完成中断。静态 ORC 构建可在命令中追加 `--engine orc`。

```sh
cd examples/n4b
xumi bench conv_dma_loop.xum --plan task.toml --image DATA=data.hex \
  --lib ConvControl.xum --lib ConvDma.xum --lib ../dma/DmaPlan.xum --lib ../dma/SharedRam.xum \
  --lib ../n4a/ConvEngine.xum --lib ../n4a/restart/ReConv.xum \
  --lib ../conv/TileQueue.xum --lib ../conv/tile_bank.xum --lib ../conv/tile_engine.xum \
  --lib ../conv/Accumulate.xum --lib ../conv/Writeback.xum --lib ../conv/Quant.xum > report.json
```

查看报告中的 `crosses`：第 2355 拍首个累加值应为 `0xffff77bf`（−34881）；第 2943 拍在 `0x800045ac` 写入末三个量化字节 `0x00dbf90e`，掩码 7 保留最高字节，第 2944 拍完成。两种引擎的全部 82 次读和 219 次写已逐笔对照[独立参考数据](../../experiments/n4a/layout.py)。
