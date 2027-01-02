# Cyclone V：两份接脚修改能否改到相同的物理列

[原生三次调用](../experiments/stage194/targets/cv-bank/README.md) · [测试前判据](../experiments/stage194/targets/cv-bank-plan.md) · [独立读回](../experiments/stage194/targets/cv_bank.py)

**一次编制，交替换电路和接脚。** `5CSEBA6U23I7` 的 FPGA 部分在 [Mistral 665cb3c2](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/data/models.txt) 中对应 `se120b` 与 SX120F。此前[反相选择](stage-194-cv.md)、[同块的两张五输入表和跨区互连](stage-194-cv-logic.md)分别交付 4、60、19 字节，无法从中判断两次换钟是否真的写到相同的裸片坐标。这里将它们放到同一份[静态描述](../experiments/stage194/targets/cv-bank/device.toml)。观察点位于芯片内部，不与任何封装球等同。

## 第 1,296,531 字节的第 2 位

裸列按 [SX120F 几何](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cvd-sx120f.cc#L32-L52)和 [Mistral 普通未压缩传输的读写次序](https://github.com/Ravenslofty/mistral/blob/665cb3c249458018d34f9edac6fdccd43fe797c4/libmistral/cv-files.cc#L95-L108)给出。去掉每一列的前 28、后 8 字节，保留全部 220 个 32 位小端数据字。对有定义的 `(x,y)`，用 `y+16` 除以 220；余数是列内字号，31 减商是该字内的位号。位和字节偏移均从零计。

例如选择第一个 RCLK 时，要查 (1473,1156)。1172 除以 220 得 5 余 72。第 72 字、位 26 对应载荷字节 `1473 × 880 + 72 × 4 + 3 = 1,296,531` 的第 2 位。第二个 RCLK 的 (1474,1070) 则在字节 1,297,947 的第 3 位。[完整文件中的相应偏移](stage-194-cv.md#未压缩-rbf-中应该查哪里)还要另算外围和每列开销。

```sh
od -An -tx1 -N1 -j 1296531 "$out/link/image.bit"
od -An -tx1 -N1 -j 1297947 "$out/link/image.bit"
```

这里的 `out` 沿用[调用示例](../experiments/stage194/targets/cv-bank/README.md)。对 `crossing` 预期分别为 `04` 和 `08`。未使用的扇区和水平钟必须写断开码，不能把“当前没有走线”理解为全部清零。

## 只声明一次扇区反相

相同 RCLK 的反相不能既当可选开关，又当独立反相单元同时导通。每一条物理输入在本包只有一种表示：

| 设计 | 入口与观察点 | 一处改动的预期 |
| --- | --- | --- |
| `pair` | 两路 GCLK 经固定反相模式选入 SCLK，观察 HCLK；另有 GCLKFB 与另一路 RCLK | 互换 HCLK 观察脚，两组水平选择从 130、6 换为 6、130 |
| `crossing` | 两路 RCLK 经反相开关分发到 TCLK；两向数据分别过 H3 | 互换 RCLK 接脚，仍应只改上述四位；单改西侧 GIN，只有东行 H3 从 128 变为 20 |
| `split_match` | ALM 0 或 5 内共享两个标签脚的两半表，观察表的原始结果 | ALM 0 上 KEY 从 9 改为 25 只改字节 1,328,351 和 1,337,151 的最低位 |

两类表示是片内观察边界，不表示硬件只有这些用法。没有把未知极性的 ALM 输出硬接到 GIN。RCLK 只作为内部端点，不宣称对应两个独立外部时钟。

## 复核范围

手动运行 GitHub Actions `validation=pir`。在编制包复查时按实际驱动、掩码位和未用码逐条核对。每份交付先从 6,692,400 个原生字节检查非活动区域，再按已登记的物理坐标提取各局部字段并恢复逻辑、连接及极性；最后与布局对账。另对测试副本的所有列插入独立序号，排除全零列换序后难以察觉的问题。原件中的 `status` 只指这些联合检查。

**这是裸列物理投影，不可烧写。** 7,605 列覆盖的是地址排列，不是全片语义。未观察区域以零占位，不代表器件默认值；没有 ORAM、PRAM、帧头、列校验、尾部、外部引脚行为或完整速度角。时钟信号只比电平，不签核时序或动态切换。
