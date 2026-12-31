# 4×4 脉动阵列上的 INT8 卷积

从仓库根运行。第一条命令检查首块写回、任务取消和量化边界；第二条导出默认顶层 [Conv](Conv.xum)。

```sh
xumi project examples/conv/xumi.toml --matrix
xumi project examples/conv/xumi.toml --emit sv > Conv.sv
```

每层输入为 7×9×3，五个 3×3×3 卷积核生成 5×7×5 个结果。每次输入握手同时送入四个激活值和四个权重，最低字节是第 0 路。[双槽队列](TileQueue.xum)按深度分成四对[存储体](tile_bank.xum)，将激活矩阵转置后交给[同步阵列](tile_engine.xum)。每个输出块累加七次，最后一次只用前三个存储体。

| 配置 | 可核对的结果 |
| --- | --- |
| [layer](short.jsonl) | 140 拍。第 124 拍沿后，地址 0 的累加值为 −9024，量化值为 −104。首块写出 16 项，地址依次为 0～3、5～8、10～13、15～18。 |
| [restart](restart.jsonl) | 第 6 拍沿前已有发射请求，`clear` 优先取消，沿后队列为空。第 10 拍沿后新块就绪。 |
| [quant](quant.jsonl) | 第 2 行输入 0，通道 1 加偏置 −128，乘 3 后除以 256 得 −1.5。[取偶并饱和](Quant.xum)得到 −2，输出位串为 254。 |

以采样 `launch` 的上升沿为第 0 拍，`raw_done` 在 +14 拍沿后拉高，右下角结果到 +15 拍才落入寄存器。[ReConv](../n4a/restart/ReConv.xum) 在 +16 拍累加整块。把阵列结果的采样提前一拍，`layer` 会在第 21 拍报告 `partial` 不匹配。

[寄存器接口](../n4a/README.md)和 [DMA 整层任务](../n4b/README.md)复用同一个可清除的计算引擎。要查看低有效异步复位版本的阵列与逐单元探针，见 [TinyTpu](../tiny_tpu/README.md)。
