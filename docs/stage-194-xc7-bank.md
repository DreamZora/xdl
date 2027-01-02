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

## X-Ray 能否从 Xumi 的原始命令字流恢复每一帧

[Actions 53242211922](https://github.com/DreamZora/xumi/actions/runs/53242211922/job/164879932139)（Xumi `944fff30`，Project X-Ray `c9f02d85`，DB `0a0added`）按[报文与反例](../experiments/stage191/word-checks.md)交付十份命令字流，再让独立编译的 [bitread](../experiments/stage194/targets/xray/README.md) 读取原件。该作业中 Cyclone V 的地址检查另有失败，未计入本项。

每份文件 2,189,764 字节。[Xumi 的结果](../experiments/stage194/targets/xc7-transport/evidence/53242211922/report.json)含 547,420 个数据字，校验覆盖实际寄存器地址和数据。上游 [bitread 的结果](../experiments/stage194/targets/xc7-transport/evidence/53242211922/xray.json)各自恢复了 **5,408 个配置帧、546,208 个字**，按实际地址次序连同纠错位逐字一致。相差的 1,212 字正是六段末尾的 12 个补帧。此前逐项核对的三种电路、布局和裸载荷均未改变。

| 输入 | 原稿 CRC | 改稿 CRC | 撤回 |
| --- | --- | --- | --- |
| 过滤器 | `e0151c78` | `8d1f20cd` | 全部字节恢复 |
| 两向告警 | `64ae2503` | `fdac60a3` | 全部字节恢复 |
| 行存储 | `e590c378` | `a54e3323`，另改地址来源为 `0ab33751` | 全部字节恢复 |

- 将 ID 改成 `0362c093`，上游读取器非零退出且未交付帧。若不用 `-C`，会丢掉 ECC，首个错位在 `0x00400114`。若以合法改稿冒充原稿，校验本身通过，两个实际真值行仍被查出。
- [原生读回](../experiments/stage194/targets/xc7-transport/evidence/53242211922/original.tar.xz)另拒绝坏 ID、计数、帧内纠错、传输校验、结束命令和截断；交换数据并重新计算校验后能读出两行的相反值。这里是可独立读取的未压缩写入报文，**不含 START，不是可下载的器件镜像**。

## 两个真实输入焊球和两种输出去向

[独立封装观察窗](../experiments/stage194/targets/xc7-io/README.md)取 CPG236 的 K17 和 L17，通过 ILOGIC 和跨瓦片连接进入同一张表的 A3、A5，O6 经返回通路和 OLOGIC 到 M19 或 M18。读回时还要确认输出三态控制接地；只看正确的 LUT 真值不能证明焊球已被驱动。

同一修订的 [10 份交付](../experiments/stage194/targets/xc7-io/evidence/53242211922/report.json)包含两种输入顺序 × 两种输出去向 × 两种函数，以及直接读源和恢复。每份核对全部 64 行。将 `a & !b` 改成 `a ^ b` 只改动 16 个数据位；换输出时两项控制从 `0,1` 变为 `1,0`。52 对跨瓦片导线和 41 条有向连接按公开表核对。错误封装、断开输出、重算 ECC 后的错输入或错使能均被检出。撤回得到相同电路、布局及[原始载荷](../experiments/stage194/targets/xc7-io/evidence/53242211922/original.tar.xz)。

封装例与前面三设计的命令试验分开。封装例只输出 FDRI，不使用真实 I/O 电气模型；[上游 11 条缺延迟的边](stage-194-xc7-delays.md)不计作零延迟。未覆盖的 I/O 组、上电及装载行为不能签核。

## 按 A1 至 A6 顺序写包，四个设计共用一张表所在的图

不再需要把可接通的 A3 和 A5 填到输入列表的前两位。[旧程序的首个反例](../experiments/stage188/reachable-pins.md)在 I0、I1 处找不到通路。[修复后](stage-188.md#按物理可达性安排表脚)，[自然顺序的十份交付](../experiments/stage194/targets/xc7-io/evidence/53248184263/report.json)与手工调序时的实际接线和载荷分别相同。再断开 K17 到 A3 的通路，观察 `a & !b`：

| 走线 | A3 / I2 | A5 / I4 | 64 行 INIT |
| --- | --- | --- | --- |
| 原稿 | K17 | L17 | `0000f0f00000f0f0` |
| 断路后 | L17 | K17 | `0f0f00000f0f0000` |

只换线不换真值会在物理第 4 行出错。再断开 K17 唯一剩余入口，原生交付拒绝；恢复后[原件](../experiments/stage194/targets/xc7-io/evidence/53248184263/original.tar.xz)一致。

[Actions 53248184263](https://github.com/DreamZora/xumi/actions/runs/53248184263/job/164899069774) 用 `6b93cfcc` 将焊球通路并入[原有三设计的器件包](../experiments/stage194/targets/xc7-transport/README.md#包含四个焊球的同一张物理图)。154 个位置、315 根导线、198 条边。两个入口共享同一张物理 A6LUT，不能重复占用；IMUX 和 O6 三段直连单列，不多写配置位。

- [同一编制包的 20 份交付](../experiments/stage194/targets/xc7-transport/evidence/53248184263/pads.json)分别复现十份片内与十份焊球载荷。原稿发送校验为 `98bc2e92`，撤回相同。占用已用焊球、删除一条固定连接、使用另一封装均拒绝。
- 对焊球十份，先用上游 [bitread](../experiments/stage194/targets/xc7-transport/evidence/53248184263/xray-pads.json) 各读 5,408 帧、546,208 字，再用返回值核对接脚、选源、输出三态使能和 64 行。用合法的其他接法冒充原稿也会被检出。另查[原始传输](../experiments/stage194/targets/xc7-transport/evidence/53248184263/original.tar.xz)中六组填充。
- 只有焊球设计使用实际外部端点。其余三项仍是片内探针。没有完整外围和时序，未发 START，不可下载。

## 保持编制包不动，限定工程能走的开关

[Actions 53263409507](https://github.com/DreamZora/xumi/actions/runs/53263409507) 的 `11df2ab2` 对同一份四焊球编制包，仅在 `--pins` 文件里禁用 `INT_L_X2Y25.IMUX_L0.EE2END0`，K17 转入 A5，L17 转入 A3。查找表同时重排，INIT 为 `0f0f00000f0f0000`。与先前直接删除开关的对照相比，[全部 2,189,680 字节](../experiments/stage194/targets/xc7-io/evidence/53263409507/original.tar.xz)相同；[独立读回](../experiments/stage194/targets/xc7-io/evidence/53263409507/report.json)同时核对 64 行、实际导通路径和输出。再禁用 K17 的 A5 入口则搜索失败且未交付。撤回后网表、布局和载荷恢复。这一轮是 FDRI 观察窗口，不是全器件布通率。
