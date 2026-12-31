# DMA：从配置寄存器到 RAM 写入

从仓库根运行。清单列出所有 Xumi 模块、8 个 32 位字的初值和逐拍预期。

```sh
xumi project examples/dma/xumi.toml --matrix
xumi project examples/dma/xumi.toml --config copy --emit sv > copy_demo.sv
```

| 配置 | 电路 | 可核对的结果 |
| --- | --- | --- |
| [copy](copy_demo.xum) | AXI4-Lite 写配置 → 单笔 DMA → 共享 RAM | [36 拍](copy.jsonl)：复制 7 字节，忙时拒绝改址；第二次复制注入写响应错误 |
| [pair](DmaPair.xum) | 双槽、两个 ID | [13 拍](pair.jsonl)：从 `0x80004ffc` 跨页，7 字节拆成 4+3；ID 1 的 R 和 B 都先返回 |
| ordered | 同一双槽电路，`IDS=1` | [13 拍](ordered.jsonl)：两笔都用 ID 0，响应按序；写出数据、末拍掩码与双 ID 相同 |

## 看清楚哪一拍真正写入

`copy` 的时钟上升沿采样，第一拍同步复位。向 `0x2000`、`0x2004`、`0x2008`、`0x200c` 依次全字写入源址、目的址、字节数和命令（1 启动、2 确认）。配置口同时给 AW/W，`cfg_ready` 为 1 时才能提交。传输引擎分别握手 AW 和 W。

- 从 `0x80004000` 复制到 `0x80004010`。第 16、18 拍沿前 `wr_fire=1`，掩码依次为 15、7。第 19 拍收到写响应后才置 `done` 和 `irq`。
- 第二笔向 `0x80004018` 写一个字节。第 32 拍写入并注入错误，第 33 拍报告 `error` 和 `irq`，已写字节保留。复位不清空 RAM；第 34～36 拍扫描字 4、5、6，应读到 `44332211`、`bb776655`、`00000011`（十六进制）。

[DmaPlan](DmaPlan.xum) 在 16 KiB 窗口内检查字对齐、区间不重叠和 1～4096 字节长度，每次最多搬四个字，不越过任一端的 4 KiB 页界。[SharedRam](SharedRam.xum) 只接收首页前 `D` 个字（默认 256，最多 1024）。整笔突发超出容量时返回错误，不写入首拍。
