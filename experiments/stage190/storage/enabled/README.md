# 单口 RAM：独立的选择与写入脚

2027-01-01 · 基线 `95c5cc45` · [端口合同](../../../../docs/stage-190-storage.md) · [初值传输](../../../stage191/initialization/README.md)

[上一轮](../../../../docs/stage-197-init.md)把使能固定为一，不能用来核对停读或禁止写。
这里按 [TD 自有输入](../../../stage197/tdinit/sample.v) 的 512 × 18、单上升沿、无复位、写时保持输出建立片内观察点。
`en` 和 `we` 分别对应逻辑端口 enable 和 write，不假定真实物理脚或位址。

## 先核对四行真值

读请求为 `en & !we`，写请求为 `en & we`。两者互斥不能单独证明允许直连。
只有实际脚 `EN`、`WE` 满足下表，才可直接交给高有效 `shared_hold`。
不要求关断时 WE 固定电平。原来用两个请求构造 EN 和 WE 的接法要保留为候选，避免直连接线不可达时丢解。

| en | we | 实际动作 | 数组 | 输出 |
| --- | --- | --- | --- | --- |
| 0 | 0 | 无 | 保持 | 保持 |
| 0 | 1 | 无 | 保持 | 保持 |
| 1 | 0 | 读 | 保持 | 本沿读数 |
| 1 | 1 | 写 | 本沿更新 | 保持 |

- [Yosys 890d9304 的端口说明](https://github.com/YosysHQ/yosys/blob/890d930490ade901aa9cd5f9406ac8a476d7964f/passes/memory/memlib.md#L318-L328)区别控制整个端口和仅控制读取。`rdwr no_change` 不允许写操作覆盖上次读值。[#5688](https://github.com/YosysHQ/yosys/issues/5688) 的掩码接错在 [#5696](https://github.com/YosysHQ/yosys/pull/5696/files) 修正并增加 `tests/arch/gowin/bug5688.ys`。这里只借鉴逐脚核验方法，不能用综合成功、资源个数或读口数据推断正确写入。
- [已有读写沿反例](../../../../docs/studies/pir-regressions.md)要求核对每个实际有效沿。初始地址 0、1、510、511 分别为 1、256、512、131072，其余全零。先读 1 得 256；停读、禁止写、写 511 为 131073 均保持 256；再读 511 得 131073。随后禁写该字，换到 0，读回应仍为 1。恢复原稿必须重新得到 1,164 字节报文，校验 AF32；首个有效读之前不承诺输出。
- 改变与门输入次序、交换请求声明顺序对应的求值先后或使用读新，仍应只用 48 个端口位和一块 RAM，零表、零触发器、零开关。EN、WE 分别连到 en、we。按每次交付检查 9 根地址线、18 根数据和 18 根输出线。显式全零仍须发完整报文，未知不能接在已初始化模式上。
- 读条件改成 `en` 时读写可能同时生效，必须拒绝。只改写请求的工作条件即使仍互斥也不能丢条件。只改写脚有效电平、只换一根地址线、去掉直连，都不能用旧解掩盖。另测互补的低有效控制、带复位的实际使能和仅支持原门控接线的模式；不把折叠用于 schema 1。
- 这是公开数字试验。缺完整时序场景，显式选档必须拒绝。不能据报文推断已经恢复物理写入、封装接线、速度等级或整片位流。

手动 Actions `validation=pir` 包含 `cargo test --locked --test fabric_storage`；`physical-kits` 另验解包程序。新建交付目录，首条命令产出初始化报文，第二条检查交错的读写和停顿：

```sh
d=experiments/stage190/storage/enabled
xumi implement "$d/enabled.xum" --device-data "$d" --pins "$d/pins.json" \
  --image "DATA=$d/rows.hex" --out target/enabled-bank
xumi "$d/enabled.xum" --image "DATA=$d/rows.hex" --events "$d/ticks.jsonl"
```
