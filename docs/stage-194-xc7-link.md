# Artix-7：让两条反向数据通路同时越过时钟区域边界

[登记与反例](../experiments/stage194/targets/xc7-link-plan.md) · [隔离复跑](../experiments/stage194/targets/xc7-link/README.md) · [原局部回传](stage-194-xc7.md)

南端上报 9，北端上报 21。两端都开着告警、没有确认。把南端的正常值从 9 改为 41，哪一侧会亮？[双向告警](../experiments/stage194/targets/xc7-link/peer_alarm.xum)在发送端判断是否异常，接收端再决定要不要告警。因此应是**北侧告警、南侧保持安静，改动的配置位却都在南侧**。读错一个帧段或把两个方向并成一根线，都会影响结果。

## 看相邻两行中间多出来的那一块

[静态声明](../experiments/stage194/targets/xc7-link/device.toml)把同一对 A 表分别放在 [CLBLL_L_X2Y49 和 CLBLL_L_X2Y50](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json#L8062-L8101)。南端 X0Y0 的位置在物理网格第 105 行，北端 X0Y1 在第 103 行。两块 [INT](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json#L118109-L118146) 之间的第 104 行是 [BRKH_INT_X2Y49](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tilegrid.json#L6041-L6050)。两侧各有一个可编程开关，中间是一个有方向的固定开关。

| 方向 | 起始开关 | BRKH_INT 内的固定开关 | 终点开关 |
| --- | --- | --- | --- |
| 南 → 北 | [L12 → NR1BEG0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L2499-L2500) | [NR1BEG0 → NR1BEG0_SLOW](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_BRKH_INT.json#L87-L113) | [NR1END0 → IMUX_L0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L508) |
| 北 → 南 | [L12 → SL1BEG0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L2899-L2900) | [SL1END0_SLOW → SL1END0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_BRKH_INT.json#L199-L225) | [SL1END0 → IMUX_L0](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L511) |

表中 L12 指 `LOGIC_OUTS_L12`。按[原绑定](../experiments/stage194/targets/xc7-link/pins.json)，两端均用 X0.A 发送、X1.A 接收。对调任一端的角色，该侧发送改用 L8，接收改用 IMUX_L1。固定开关的两个端点分别由[南侧](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L28725-L28912)和[北侧](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L27845-L28032)线对确定。`_SLOW` 在北侧，不能把后缀理解为传输方向。

## 从镜像定位真值

两区各取第 2 列的 36 帧；先上半区，再下半区。每段末尾有两帧填充。计入填充后字节长度为 `2 × 38 × 101 × 4 = 30,704`。北端只取字 0、1，南端只取字 99、100。区域切换不改变帧内第 50 字低 13 位的 ECC 位置。

[南端 X0.A 正常码 9](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L22)和[正常码 41](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L54)用同一个次帧 34，第 99 字的位 15、7。除 ECC 外，改码应只翻这两个位，字差为 `00008080`。换成 X1.A 后，两行位号不变，帧号向前移 6。按原始绑定读出两份镜像的对应字：

```sh
for f in original edited; do
    od -An -tx1 -N4 -j $((404 * (38 + 34) + 4 * 99)) "$f/image.bit"
done
```

**验收边界。** 这里跨越两个真实时钟区域，传输的是组合数据。片内观察点没有封装 I/O，未投影位置的零不代表整片默认值。固定边不意味着零延迟，公开表的四列原始延迟也不代表 35T −1 完整工作角。两段帧数据没有整片数据和加载命令，不能用于上板。完整目标仍见[迁移合同](roadmap.md#从算法改进到厂家对照)。

## 50 份原生交付，八种帧内容

2027-01-01 UTC · [Actions 53206757336](https://github.com/DreamZora/xumi/actions/runs/53206757336/job/164766140373) · Xumi 0.1.0-alpha.1 [受测修订 479088d4](https://github.com/DreamZora/xumi/tree/479088d4accee96ad09b6d20acb96a741cbbe1b6c47ec8295829ba1f13028403) · Ubuntu 26.04 x86-64，Rust 1.99.0，release 默认构建。

[两版源级仿真](../experiments/stage194/targets/xc7-link/evidence/53206757336/xc7-window.json#L2759-L2789)各通过 257 项。直接读声明与只交编制包分别交付四种收发绑定、两版正常码、三个种子（1、7、41）和一次撤回。[25 组配对](../experiments/stage194/targets/xc7-link/evidence/53206757336/xc7-window.json#L2790-L4516)的电路、布局和镜像逐字节一致，改种子不改帧，撤回恢复原件。只换正常码时，种子 1 的原始绑定读数如下：

| 位置 | 9 → 41 |
| --- | --- |
| 南端 X0.A 真值 | `fffffffffffffdff` → `fffffdffffffffff` |
| 帧 `0x00400122` 字 99 | `00007fff` → `0000ff7f` |
| 同帧字 50（ECC） | `00001fcf` → `00000fc7` |

[独立读取器](../experiments/stage194/targets/xc7_link.py)在每份镜像的 7,272 条 INT 选择条件中找到四条有效选择，据此核对两个方向的全部输入、65,536 组双向组合及接收表空闲脚的 4,096 组单向输入。先从帧字节和公开表还原连接与真值，再和实际布线对账。

- [重算 ECC 的 270 个故障](../experiments/stage194/targets/xc7-link/evidence/53206757336/xc7-window.json#L4517-L7488)全部检出，包括每张表 64 位和每个方向 7 个选择位。例：翻转帧 `0x0000011c` 字 0 位 0，北端首差在行 3、空闲脚取 7；只验空闲脚全零会漏掉这次故障。
- [定向故障](../experiments/stage194/targets/xc7-link/evidence/53206757336/xc7-window.json#L2704-L2732)中，增加一位导致第 5 个开关误开；再清除原选源位后，开关数恢复为 4，但北侧从南侧 L8 而非 L12 取数。另检出中间少一帧、填充污染和上下片互换。
- [生产侧拒绝](../experiments/stage194/targets/xc7-link/evidence/53206757336/xc7-window.json#L7489)北向桥反写、使能脚互换和无完整模型的时序三级请求。原始绑定下整份电路共用到 28 个开关，报告中 28 个开关均缺适用延迟，36 条单元弧和 6 条输入到输出路径均缺覆盖，时序仍为 `not_verified`。

[交付归档](../experiments/stage194/targets/xc7-link/evidence/53206757336/deliveries.tar.xz)包含全部隔离请求、输入、退出记录和输出；如需复查表中初版字 99，取成员 `xc7-link/00-9-1-direct/work/out/image.bit`，偏移量为 29,484 字节。
