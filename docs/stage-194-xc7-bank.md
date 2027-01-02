# XC7A35T：一次参数修改在全地址序列中的位置

[原生复跑](../experiments/stage194/targets/xc7-bank/README.md) · [独立判据](../experiments/stage194/targets/xc7-bank-plan.md) · [原来两张表怎样连](stage-194-xc7.md)

把过滤器的保留值从 8 改成 9，为什么要查相距 404 字节的两处数据？[SLICE_X0Y25 的 INIT 位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L13-L76)把两个输入行分别排在次帧 35、34，正好相隔一帧，顺序与键值相反。两处均在字 51 位 15。按零起点计数：

| 键值 | 帧地址 | 不含 ECC 的配置位 | 载荷字节、位 | CODE=8 → 9 |
| --- | --- | ---: | --- | --- |
| 8 | `0x00400123` | 9,526,655 | 1,197,258，位 7 | 0 → 1 |
| 9 | `0x00400122` | 9,523,436 | 1,196,854，位 7 | 1 → 0 |

## 数据位与文件偏移分两步算

[器件描述](../experiments/stage194/targets/xc7-bank/device.toml)沿用[片内约束](../experiments/stage194/targets/xc7-transfer/pins.json)所指的 `xc7a50t` [共享网格](stage-194-targets.md#artix-7-xc7a35tcpg236-1)和 35T 资源配额。修订 `xray-0a0added-fdri-1` 的列长度只取 [35T CPG236 −1 的 part.json](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1/part.json)（[CC0 1.0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/LICENSE)）。[FAR](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/frame_address.cc#L17-L26) 由高到低为总线、半区、行、列、次帧。一列一条记录，次帧连续递增，到下一列重新指定起址。

| 总线 | 半区与行 | 列数 | 实帧数 | 起始 FAR |
| --- | --- | ---: | ---: | --- |
| CLB_IO_CLK | 上 0 | 44 | 1,532 | `0x00000000` |
| CLB_IO_CLK | 上 1 | 38 | 1,320 | `0x00020000` |
| CLB_IO_CLK | 下 0 | 44 | 1,532 | `0x00400000` |
| BLOCK_RAM | 上 0 | 3 | 384 | `0x00800000` |
| BLOCK_RAM | 上 1 | 2 | 256 | `0x00820000` |
| BLOCK_RAM | 下 0 | 3 | 384 | `0x00c00000` |

- **逻辑地址。** 每帧 101 字，字 50 低 13 位留给 ECC，可写 `101 × 32 − 13 = 3,219` 位。[旧观察窗](stage-194-xc7.md)始于下 0 的列 2、次帧 16，前面有 `1,532 + 1,320 + 42 + 30 + 16 = 2,940` 帧。给原来的表基址和开关位统一加 `2,940 × 3,219 = 9,463,860`，表内行序不动。
- **文件地址。** [每段末尾另有两个全零帧](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L80-L105)。前两段共四个，旧窗起始偏移为 `(2,940 + 4) × 404 = 1,189,376`。字按大端传送，字 51 的位 15 在帧内偏移 `51 × 4 + 2`。旧窗末尾另加的两帧在这里不再需要，该列后直接接下一列。总长 `(5,408 + 6 × 2) × 404 = 2,189,680` 字节。

## 零帧能证明什么

未投影的逻辑和 RAM 位清零，不能从连续的零判断空列顺序。须另按原始列长检查编制结果中的每个帧地址、配置源位置和分段；载荷本身则用来核对传输长度、ECC、填充和真实写入。

[X-Ray 的料号目录](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a35tcpg236-1)不含 `required_features.fasm`。这不表明上电时无需外围设置。[PUDC_B 与同组 I/O 补写](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L184-L269)另有触发条件，片内过滤器不涉及。输出仅为配置数据输入寄存器（FDRI）的载荷，未带同步、包头、器件标识、地址写入、启动命令或板级引脚配置，**不可下载到器件**。

## 配置地址变多，原来能放的位置不能消失

[第一轮](../experiments/stage194/targets/xc7-bank/evidence/53233872459/report.json)核对了地址并拒绝过期编制包，实际过滤器却无法交付。`32535b88` 因配置区大改用抽样，四次都没找到能接通的两张表。[限定活动图的回溯](stage-188.md#小图也能有很长的配置文件)保留抽样的已有解，只在同样条件下搜不到解时追加有上限的联合搜索。不改变样本或指定答案。

[Actions 53236032305](https://github.com/DreamZora/xumi/actions/runs/53236032305/job/164860160873) 的 Xumi `0869eb99`、Ubuntu 26.04 x86-64。实际结果见[逐稿数据](../experiments/stage194/targets/xc7-bank/evidence/53236032305/report.json)及[独立原件](../experiments/stage194/targets/xc7-bank/evidence/53236032305/transfers.tar.xz)。

- 从器件声明和原生编制包各交付原稿、改参和撤回三次，均为 2,189,680 字节。每次核对 256 个输入和 8 种未用脚组合，对照原来的位置、路径和 20 个有效帧；断开必要路径时拒绝。修改只触及表中两位和相应的校验，撤回后全部字节恢复。
- 另在测试副本加入 43,252 个标记位，令全部 5,408 个实帧可区分。每个地址和序号都命中，12 个补帧均全零。即使重新计算校验，调换首尾仍在序号 1 处发现 5,408；调换两个有效次帧则在输入行 33 首次报错。
- 未用 RAM 末帧额外置位后修好 ECC，原生读回能读出该位，但独立检查拒绝非活动区变化。这一区别很重要：格式正确不代表配置意图正确。本轮未给这个未使用的 RAM 赋予有效存储语义，也没有发出下载命令。

## 一份器件包交替生成逻辑、跨区和存储

[编制一次、换三种设计](../experiments/stage194/targets/xc7-combined/README.md)，不再为每个设计换器件描述。保留上面的 Xumi 实现和制包入口，按真实列位置合并 301 根导线、150 个位置与 182 条有向连接，逐项对照 X-Ray 的 19,200 个不同参数位（12 张表 × 64 行 + 1,024 × 18 个 RAM 初值位）。Y25 和 Y49 共用一列帧，不共享写入位置。

[Actions 53237613059](https://github.com/DreamZora/xumi/actions/runs/53237613059/job/164865212820) 在 `fe53cc4a` 使用同一编制包，按[预登记](../experiments/stage194/targets/xc7-combined-check.md)交错执行原稿、改稿与撤回，另加一次混合接脚。10 次均生成 2,189,680 字节，三个撤回的布局、电路和镜像分别与原稿逐字节一致。[报告](../experiments/stage194/targets/xc7-combined/evidence/53237613059/report.json) · [原始交付与失败记录](../experiments/stage194/targets/xc7-combined/evidence/53237613059/deliveries.tar.xz)

| 改动 | 实际差分（另有对应 ECC） | 独立读回 |
| --- | --- | --- |
| 过滤键 8 → 9 | `0x00400122`、`0x00400123` 字 51 的位 15 | 每稿 2,048 项，输入和空脚取值逐项核对 |
| 南端正常值 9 → 41 | `0x00400122` 字 99 的位 7、15 | 65,536 组双向输入，另查 4,096 组空脚值 |
| 地址 1023 的初值 `30000 → 10000` | `0x00c0007f` 字 17 的位 31 | 每稿 2,060 个电平事件，写入只发生在 0 和 1023 |
| 地址低五位改从下邻进入 | 变化只在 28 个控制帧内 | 低五位来自 Y0，高五位仍来自 Y10；完整初值区未变 |

把跨区的字 99 写入过滤器、在告警工程内多写 RAM 或换成另一个合法选源，重新计算 ECC 后也都能检出。原片内引脚表若仍声明旧器件名则被原生入口拒绝。三个工程分别生成，未验证三者同时占用和互连；仍缺外围、封装 I/O、完整时序和装载步骤。
