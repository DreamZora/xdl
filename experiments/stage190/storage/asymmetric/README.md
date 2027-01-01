# 190 · 由读地址低位选出一个窄字

2027-01-01，基线 `61a979a5`，实现前登记的公开题。独立于冻结后的保留工程。
不改 Xumi 源语言、解释器或 RTL；物理映射要从已有源图证明能吸收选择器。
此前 [等宽分银行](../README.md)不能用一个块交付此电路。

## 为什么要同时测几何与行为

- [安路 DS300 v3.9.8](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/数据手册/DS300_Eagle_Datasheet.pdf)
  第 18 页表 2-2-5 与 [TN308 v1.3](https://anlogic.oss-cn-shanghai.aliyuncs.com/web_doc/工具与资料下载/技术文档/EG4/技术笔记/hv7834hbf86r32q34/TN308_EG4%20内部块RAM用户指南.pdf)
  表 6 支持简单双口 512×18 写、1024×9 读，不支持同一写宽直接配 1024×8 读。
  DS300 第 12 页另警告两口同址一写一读时读值未知。不能把单口的读旧选项套给跨口冲突。
- [Yosys 异宽存储推断限制](https://yosyshq.readthedocs.io/projects/yosys/en/latest/using_yosys/synthesis/memory.html#asymmetric-memories-via-part-selection)
  提醒：切片写法本身不保证能推断物理端口。这里不仅要认出切片，还须证明选字与读请求锁步。
  参照[旧读回反例](../../../../docs/stage-175.md#回读必须从镜像开始)，验收必须从实际镜像恢复状态。
- 本题故意使用**合成器件**，声明逐位写掩码、同沿读旧、停读保持和固定直连。
  这两项写入和冲突保证不是 EG4 声明；没有实证不得把此包用于该器件。

## 先定镜像与逐拍预期

写入行号为 `wr`，读地址为 `rd`。在同一上升沿按 `re` 采样行号 `rd[9:1]` 与分量 `rd[0]`。
偶地址取最低 9 位，奇地址取最高 9 位。对 0 ≤ i < 512，初始行 i 的低、高分量分别为
`i XOR 0x0b6`、`i XOR 0x12d`。镜像为地址递增、字内低位在前的 9,216 位，按字节低位先装，
再接唯一启用字节 `01`。解码全部 1,024 个分量，须检出初值改位和启用位丢失。
电路除 I/O 外仅含一个存储块，逐脚核对读写时钟、使能、地址、数据、掩码和输出位序。

下表数据、掩码与读值为十六进制，其他列为十进制。读写同时进行时先取旧值。

| re | rd | we | wr | d | mask | q |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 0 | 1 | 0 | 3ffff | 20101 | 0b6 |
| 1 | 1 | 0 | 0 | 0 | 0 | 12d |
| 0 | 0 | 1 | 0 | 0 | 20000 | 12d |
| 1 | 0 | 1 | 0 | 0 | 0 | 1b7 |
| 1 | 1 | 0 | 0 | 0 | 0 | 02d |
| 1 | 1023 | 1 | 511 | 3ffff | 3ffff | 0d2 |
| 1 | 1022 | 0 | 0 | 0 | 0 | 1ff |

## 什么情况不能折叠

- 改读宽为 8、错读址宽度或少一条输出线：描述检查拒绝。源图少读一位不能冒充等价 9 位行为。
- 读改为读新、用写使能更新分量、改用未采样地址、倒转分量、增加宽字消费者或删去掩码能力：
  只有异宽硬块时拒绝，不能无声改接；恢复后重试同一输出位置并核对完整镜像。
- 选择寄存器另有消费者时保留其可见行为。带复位时不可省去清可见结果、保留数组和抑制新写的逻辑。
- 换成非 18 位写、四分量选择树，核对每一层的地址位与切片顺序。原等宽题及 schema 1 结果保留。

## 复跑

从仓库根用单个程序交付到一个新目录：

```sh
d=experiments/stage190/storage/asymmetric
xumi device check "$d"
xumi implement "$d/split.xum" --device-data "$d" --image "DATA=$d/rows.hex" \
  --pins "$d/pins.json" --opt area-3 --out narrow-build
```

[映射与镜像回归](../../../../tests/fabric_asymmetric.rs)用
`cargo test --locked --test fabric_asymmetric --test fabric_storage --test fabric_synth`。
[普通与静态版的独立复测](../../../through197/kits/README.md#异宽存储)用 Actions 的
`validation=physical-kits`，读取 `physical/features/asymmetric.json`。
