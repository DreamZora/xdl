# AHB-Lite：在等待和背压下完成一笔传输

32 位小端、单主机、SINGLE 传输。所有示例使用上升沿和高有效同步复位。从仓库根运行：

```sh
d=examples/ahb
xumi project "$d/xumi.toml" --matrix
```

- **双目标**：[AhbPair](AhbPair.xum) 在地址相位锁存目标和字节掩码，[AhbWord](AhbWord.xum) 在数据相位按字节更新。第 6 拍写 `0x1012`，等待两拍后，目标 0 从 `0x11223344` 变为 `0x11cc3344`。随后写 `0x1408` 返回两拍 ERROR，目标 1 的写次数仍为 1。
- **主机桥**：[AhbBridge](AhbBridge.xum) 用枚举区分空闲、地址、数据和保持四个阶段。第 15～18 拍，主机暂停接收后恢复，桥必须保持原读值 `0xa0000202`，即使总线输入已变化。

两项分别使用独立的引脚日程和预期值。只看其中一项用 `--config pair` 或 `--config bridge` 替换 `--matrix`。

## 三路解码与返回时序

[AhbFabric](AhbFabric.xum.in) 连接 ROM、RAM 和 I/O 三个独立端口。分别试验 RAM 字节写的地址和数据分拍接受、ROM 取指和 I/O 错误。

```sh
d=examples/ahb
out=$(mktemp -d)
for fast in 0 1; do
    xumi expand "$d/AhbFabric.xum.in" --compile -P FAST=$fast -o "$out/AhbFabric.xum"
    xumi "$out/AhbFabric.xum" --sim "$d/fabric$fast.jsonl"
done
```

默认 `FAST=0` 寄存成功响应，第 9 拍读到 `0x7c001073`。`FAST=1` 直通，省去 32 位数据和 1 位有效寄存器，第 7 拍读到同一值。两个版本的 ERROR 都保持两拍：先拉低、再拉高 `hready`。将直通版输入改用 `fabric0.jsonl` 可在第 5 拍观察到 `hready` 不符。
