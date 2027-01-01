# Artix-7 块 RAM：从两段帧读回地址级联、模式和全部初值

[独立预期](../experiments/stage194/targets/xc7-storage-plan.md) · [原生交付](../experiments/stage194/targets/xc7-storage/README.md) · [位表与接线复核](../experiments/stage194/targets/xc7_storage.py)

把 [1,024 × 18 位存储](../experiments/stage194/targets/xc7-storage/line_store.xum)的最后一字从 `30000` 改为 `10000`，第 16 位仍为 1，第 17 位清零。在[实际初值表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_bram_l.block_ram.db#L34816-L34819)中，前者位于 `INIT_3F[255]`，后者位于 [`INITP_07[255]`](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_bram_l.block_ram.db#L36864)。两位在同一帧却相隔两个 32 位字；只核对普通数据面会把改稿误判为未改动。

## 选择地址从哪一侧送来

核对 [XC7A35T-CPG236-1 的共享网格](stage-194-targets.md#artix-7-xc7a35tcpg236-1)上 [BRAM_L_X6Y5 的 RAMB18_X0Y3](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json#L3404-L3430)。这个位置使用上半块 Y1，A 口读写，输出不额外寄存，写入时保持原输出。地址、读写宽度及模式按[控制位表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_bram_l.db#L329-L410)核验。数据内容不含输出锁存器的初值。

**级联的是十根地址线，不是两个存储阵列。** `addr[0]` 从 [U5 进入地址脚 4](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_bram_l.db#L719-L728)，最高位从 U14 进脚 13。每位可独立从本地、下邻或上邻取得。两邻使用[同列的导体对](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L12530-L12745)，只有在实际使用时才在发送侧写[共用激活位](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_bram_l.db#L181)。以下以第 0 位为例，选择码按[局部位 229、230、231](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_bram_l.db#L61-L63)依次列出，均在帧 `0x0040031a`。

| 来源 | 接收侧字 17 的位 5、6、7 | 发送侧共用激活位 |
| --- | --- | --- |
| X6Y5 本地 | 0、0、0 | 无 |
| X6Y0 下邻 | 1、0、1 | 字 5 位 10 |
| X6Y10 上邻 | 0、1、1 | 字 25 位 10 |

采用 [UG473 的 18 位模式](https://docs.amd.com/api/khub/documents/9gZGbqBxtlKXxBfkBt~lAg/content#page=29)和[两组九位接线](https://github.com/YosysHQ/yosys/blob/v0.52/techlibs/xilinx/brams_defs.vh#L461-L503)，每个九位组的第九位是可独立读写的额外数据位。整字写的观察条件为两个有效字节使能同值。未从帧恢复内部使能扇出、复位和 B 口接线；不把 [WEA0…3 的四条瓦片线](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_bram_l.db#L783-L786)凭名字合并成一条。片内数据与时钟在硬块边界取样，常开由边界提供，不含外围、封装引脚和时钟树，首次有效读取前的输出不用于验收。

## 帧和字节怎样定位

控制段从 `0x00400300` 起 28 帧，内容段从 `0x00c00000` 起 128 帧，各追加两帧零。共 160 个 404 字节的帧，64,640 字节。每帧 101 个 32 位大端字，ECC 位在字 50 的低 13 位。末个内容帧 `0x00c0007f` 从字节 63,428 起，字 17 和 19 的最高位在字节 63,496、63,504。按[复跑入口](../experiments/stage194/targets/xc7-storage/README.md)交付后：

```sh
od -An -tx1 -N12 -j 63496 ram-image/image.bit
```

这里的两段帧不含中间列、完整的模式和传输命令。留白区不代表真实默认配置。**不能用于下载。**

## 一个通用步长可以省掉 18,288 个偏移

受测修订的[纯数据描述](../experiments/stage194/targets/xc7-storage/device.toml#L274-L1300)给出 18,432 个显式偏移，初始化段 146,366 字节。每八行 144 位只占一帧中的两个数据面，下一组首位却要跨 3,219 个配置位，即 3,232 位减去由编码器写入的 13 位 ECC。该修订的 `init.repeat` 要求每组是连续区间的排列，不能跨空洞。

推荐先在描述层支持**等长组、独立步长**，展开后继续使用当前绝对位址和冲突检查。对展平后的逻辑位 i，取 `(group, lane) = divmod(i, 144)`，位置为 `base + 3219 × group + offsets[lane]`，只需[前八行](../experiments/stage194/targets/xc7-storage/device.toml#L276-L283)。整组长度必须整除总逻辑位数；步长为正，局部偏移不越过步长且不能重复。展开还要查整数溢出、器件边界及与控制位的冲突。无规律的输入仍用完整偏移。不更改现有连续排列的含义。

若更多器件也需要分离字内位序和地址顺序，可将八行拆成两个小向量，行内增加 `[0,4,1,5,2,6,3,7]`，位内偏移为 `[176,192,208,224,256,272,288,304,240,184,200,216,232,264,280,296,312,248]`。取两个向量的全部组合，逐对相加得到 144 个偏移。先实现通用步长即可覆盖本例，不必在编译器内识别 DIP、RAMB18 或帧长。本次验收只使用已冻结的显式偏移。开发版的 [`init.axes` 对照](../experiments/stage191/initialization/axes.md)另验等价写法，不回填到本轮。

## 84 份交付都保留了末帧和正确的地址来源

2027-01-01 UTC · [Actions 53210315400](https://github.com/DreamZora/xumi/actions/runs/53210315400/job/164777418218) · Xumi 0.1.0-alpha.1 [受测修订 542a50d5](https://github.com/DreamZora/xumi/tree/542a50d5bfba57d604c6a8de08d444ffe0ddfe0e21d3398889cccb63855d2d3f) · Ubuntu 26.04 x86-64，Rust 1.99.0，release 默认构建。

[四种地址接线](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L8162-L9886)各跑两版初值、三种子。另测显式全零、全一、15 个标签平面及撤回，共 42 组。每组直接读声明和只交编制包各一次，网表、布局和帧逐字节一致。全本地用了 20 个地址开关；全下邻、全上邻及各占五位都用了 40 个。三种子中，改地址来源不动 RAM 内容，改逻辑位 17 不动路由。原始绑定、种子 1 的[实交文件](../experiments/stage194/targets/xc7-storage/evidence/53210315400/deliveries.tar.xz)中，末帧字 17 从 `80000000` 变成 `00000000`，字 19 保持 `80000000`，字 50 的 ECC 从 `15f0` 变成 `108f`。

- [源级事件](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L7980-L8145)每版 2,060 个，首个低电平不比较输出，另 2,059 个逐项相符。稀疏稿读到末行 `30000`，写第 0 行时保持，下一读得 `15555`。再写末行时保持 `15555`，下一读得 `2aaaa`。中途两次在高电平修改输入，均未改写第 8 行。每份配置读回后独立按相同事件执行，分别检查实际写沿。
- [标签与地址核对](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L7787-L7979)重建了 18,432 个相异逻辑位；上文每组 144 位、步长 3,219 的关系逐项与公开位表一致。把全一镜像的最后一帧换为 ECC 正确的零帧，[首差在第 1016 行](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L7508-L7544)，应为 262,143，实际为 0。分别清末行数据、DIP 最高位也能定位。只看 ECC 或最初几行会漏掉这些故障。
- [48 个单比特故障](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L9887-L10272)在修复 ECC 后分别暴露模式、地址源或共享使能错误。混合接法把最低位从下邻切成合法上邻码，两个发送侧都已激活，仍能按实际导体检出错接。
- [生产拒绝](../experiments/stage194/targets/xc7-storage/evidence/53210315400/xc7-window.json#L10273)少一个偏移、无初始化、同沿读写、首末地址脚互换和强制时序三级。撤回后恢复上邻稀疏稿原镜像。实测 96 条单元弧和 49 条路径均缺完整延迟，时序为 `not_verified`。本项验到局部硬块、地址级联与数组内容，不签收整片器件。
