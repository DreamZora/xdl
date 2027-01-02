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

## 不能只核对写入的 1

[首次编制](../experiments/stage194/targets/cv-bank/evidence/53241274767/README.md)在 7,402,520 找不到对应的真实位置。[另一份运行](../experiments/stage194/targets/cv-bank/evidence/53242211922/README.md)也在同一位停止。原因是两处 GOUT 的前 12 位分布在 1048…1050 和 1053…1055 两组列，数据把它们写成了四列和两列，错误纳入 1051，漏掉 1055。**这些错位刚好写的都是零**。按实发字节比较置一位集合无法发现这个错误。

[修复后](https://github.com/DreamZora/xumi/actions/runs/53243329134/job/164883475944) 的 `ebbb7414` 在编制后核对每条连接的全部地址和写入值，再把列包装变更前后的图、站点和绑定对齐。逐个重现两种错址均被检出。用同一份 [`columns-2` 数据](../experiments/stage194/targets/cv-bank/evidence/53243329134/report.json)交替交付 12 次，每次完整覆盖 7,605 列、6,692,400 字节。288 个有明确物理对应的位置中，150 个来自两处 ALM，138 个来自选源；不把剩余的零当作真实未用状态。另用标记副本独立确认 7,605 列无错序。

两份设计分别换水平时钟入口与跨区参考端，实际变化完全相同：字节 1,295,799、1,296,675、1,297,559、1,298,435 的最低位。第三份改 KEY 只改动原先预期的两个数据位。断路、错料号及重算后功能错误的反例见[原件](../experiments/stage194/targets/cv-bank/evidence/53243329134/original.tar.xz)。

## 从 880 数据字节到 916 字节的普通列

同一轮另用 [`records-2`](../experiments/stage194/targets/cv-transport/README.md) 原生生成 12 个未压缩的列段，每份 6,966,180 字节。对照[逐列记录](../experiments/stage194/targets/cv-transport/evidence/53243329134/report.json)，解出的数据区与对应的裸列完全相同。内层 5,301 列按位平面校验，2,304 列保留零校验；外层对每列前 914 字节计算 CRC16。单查九个停算段的 36 个边界列，首尾标志分别为 `84 3e 01`、`42 9f 00`。KEY 的两个改动在列段中移到字节 1,382,703 和 1,391,863。

首尾标志、数据、两种校验、停算槽、间隙及截短共 8 种错误均被原生读回拒绝。修好两层校验再改错表，格式检查会通过，行为检查在第 9 行检出，恢复后原行值可读。[实际输出与首差](../experiments/stage194/targets/cv-transport/evidence/53243329134/original.tar.xz)。这里只覆盖普通的配置列，不含选项与外围存储区、完整尾段或器件启动。
