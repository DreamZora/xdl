# APB 中断源

在仓库根运行。三个独立顶层都只需 `xumi`，五组配置共 99 拍：

```sh
x=target/release/xumi
"$x" project examples/interrupts/xumi.toml --matrix
"$x" examples/interrupts/ApbIrq.xum -P COUNT=32 --sim examples/interrupts/wide.jsonl
```

地址是各设备内的字节偏移。读选通为 0，写选通为 15。APB 交付看向量的 `before`，上升沿后的状态看 `expect`。例如认领成功时，沿前读到 ID，沿后该 ID 已在服务，继续读认领口将得到 0。

| 顶层 | 寄存器 | 自检要点 |
| --- | --- | --- |
| [ApbIrq](ApbIrq.xum) | 0 使能、4 原始挂起、8 读认领 / 写完成、12 服务中 ID | [四路](irq.jsonl)第 14 拍认领 ID 2，同拍新上升沿仍挂起；第 16 拍写 `0x10002` 不得完成 ID 2 |
| [ApbMtime](ApbMtime.xum) | 0、4 是计数器低、高字；8、12 是比较值低、高字 | [第 9 拍](mtime.jsonl)低字进位，第 10 拍等于比较值并拉高 `mtip`，第 25 拍 64 位回绕 |
| [ApbMsip](ApbMsip.xum) | 0 的最低位保持软件中断请求 | [写 3](msip.jsonl) 置位，部分写或错误偏移不清除，写 2 清除 |

`ApbIrq` 的 `COUNT` 默认为 4。一个 32 位使能字对应 1～32 路，位 0 对应 ID 1，小 ID 优先。ID 1、3、4 跟随电平，其余锁存上升沿。[单路](level.jsonl)检查电平保持到完成后会再次请求，[32 路](wide.jsonl)检查最高位能认领为 ID 32。
