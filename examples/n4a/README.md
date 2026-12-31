# 通过 AXI4-Lite 驱动卷积

在仓库根运行：

```sh
xumi project examples/n4a/xumi.toml
xumi project examples/n4a/xumi.toml --emit sv > ConvDevice.sv
```

[16 拍寄存器测试](registers.jsonl)先送写数据 42，再送任务号地址 `0x4000000c`。第 4 拍同时读写，读到旧值 0；第 7 拍再读得到 42。第 9 拍提前启动和第 15 拍重复上传首字均返回 `SLVERR`（2）。

[ConvDevice](ConvDevice.xum) 独立接收地址与数据，用一条记录保存写数据和字节使能。[ConvEngine](ConvEngine.xum) 从两个字节数组 RAM 各选一个字节，每四个通道字节拼成一拍，送入 [ReConv](restart/ReConv.xum)。每个输出位置的 32 位累加值和 8 位量化值保存在同一条记录中。

要运行一整层，可用[DMA 示例](../n4b/README.md)自动装入同一计算引擎。
