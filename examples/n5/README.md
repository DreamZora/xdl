# N5：八路 INT8 点积与卷积访存

从仓库根运行这组独立电路，无需下载 NVDLA。默认顶层是 [N5Dot](N5Dot.xum)，工程清单同时列出其余九个配置。

```sh
x=target/release/xumi
p=examples/n5/xumi.toml
"$x" project "$p" --matrix --events
"$x" project "$p" --emit sv > target/N5Dot.sv
"$x" project "$p" --config partial --events --emit rtlil > target/N5Partial.il
```

[dot.jsonl](dot.jsonl) 的第 2 行将每个字节都设为 `0x80`，八对 `−128 × −128` 相加得到 131072。第 5、6 行只有第 6 路参与运算，结果都是 49，但 `valid` 从 1 变为 0：它只由第 0 路的两个有效位决定。将 `drive valid` 改成归约所有有效位就会在第 6 行报错。

| `--config` | 观察点 |
| --- | --- |
| `dot`、`mask`、`sum` | 通道 0 在最低字节；循环展开八个 [N5Product](N5Product.xum) 和 [Mul8](../mac/Mul8.xum)，按相邻通道归约。掩码在 8 饱和，累加器保留符号与进位。 |
| `select`、`feature` | 地址按存储体、行、奇偶位拆分。特征地址只减一次分区跨度，重复地址可强制再读。 |
| `read_data`、`read_weight` | 步长单位为 8 字节；核对嵌套边界的优先级和下一组权重的对齐地址。 |
| `bank`、`partial` | 两块 RAM 分别为 256 × 64 位和 16 × 272 位。同址读写返回旧值，第 4 个事件读到未初始化的 `null`，第 6 个读到首次写入的字。 |
| `cursor` | 权重游标回绕、通道结束回退；第 17 个事件时钟停高，异步复位仍使地址恢复为 2048。 |
