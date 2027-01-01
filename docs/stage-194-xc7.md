# Artix-7：从相邻 CLB 和 INT 的配置帧还原键值过滤器

[预登记](../experiments/stage194/targets/xc7-transfer-plan.md) · [原生调用与复跑](../experiments/stage194/targets/xc7-transfer/README.md) · [35T 料号与共享网格](stage-194-targets.md#artix-7-xc7a35tcpg236-1)

只改一个六位保留值，配置会改到哪两帧？[过滤器](../experiments/stage194/targets/xc7-transfer/key_filter.xum)在 x、y 恰有一个为 1 且 key 不是保留值时才放行。输入 `x=1, y=0, key=8`，把 `CODE` 从 8 改到 9，输出应从 0 变为 1。整个 256 行输入集合中，两版都放行 126 行，不能用放行总数检验这次修改。

## 从输出追到两张表

[工程约束](../experiments/stage194/targets/xc7-transfer/pins.json)给的是**片内观察点**，不对应封装脚。读取输出 `LOGIC_OUTS_L8` 时，沿两瓦片的 [X-Ray 固定边](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/ppips_clbll_l.db)和[相邻线对](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/xc7a50t/tileconn.json#L101306)回到 SLICE_X1Y25 的 A 表。前两脚取自 IMUX_L6 与 IMUX_L3。第三脚接 IMUX_L0，来源要从选择位判断，不能假设它必定连向另一个 slice。

- **先确定导通。** [完整选择表](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_int_l.db#L489-L512)要求 IMUX_L0 选 LOGIC_OUTS_L12 时，minor 20、22、24、25 的字 51 位 1 置一，minor 23 同位清零。这条路从 X0 的 A 表输出，经 INT 的可编程开关返回 X1。若把 22 与 23 的这两位交换，选到的变为 LOGIC_OUTS_L0，一个未提供的上游；不能仅因选码存在、校验正确就通过。
- **再核对真值。** X0 的 A 表六脚对应 key 的低到高位。按[实际 INIT 地址](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/segbits_clbll_l.db#L13-L76)，第 8、9 行分别在 minor **35、34** 的字 51 位 15。保留值从 8 改为 9 时，前者要置一、后者要清零。X1 的 A 表用低三脚求 `(x ^ y) & (key != CODE)`，高三脚未接，必须在所有八种电平下输出相同。

## 怎样定位到文件字节

[同一份静态器件描述](../experiments/stage194/targets/xc7-transfer/device.toml)保留 8 张 O6、56 条固定边和送往各表第三脚的 8 条可选边。旧的[局部观察窗](../experiments/stage194/targets/xc7-window/device.toml)另核对全部 48 条可选边。新观察窗把范围向前扩四个次帧，让读回端能够排查其他可能的上游。两份都从 `xc7a50t` 共享网格的 CLBLL_L_X2Y25 和 INT_L_X2Y25 取物理事实。

本次 `image.bit` 是一段帧数据，约定从帧地址 `0x00400110` 读起。minor m 为 16…35，字序号 w 为 0…100，位号 b 为 0…31，皆从零起。字按大端排列，字内低位为位 0。文件字节位置为 `404 × (m − 16) + 4 × w + 3 − floor(b / 8)`，字节内位号为 `b mod 8`。因此这两行分别落到字节 7882 和 7478 的位 7。

编制包的配置地址不含派生的 13 位 [ECC](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/xilinx/xc7series/ecc.cc#L18-L62)。对本例两瓦片的字 51、52，配置位地址为 `3219 × (m − 16) + 32 × w + b − 13`。字 50 的低 13 位由编码器写入；这两个字以外的数据位均作为观察区留白。20 个 404 字节的帧，再加[段末两帧零](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/lib/include/prjxray/xilinx/configuration.h#L73-L96)，合计 8,888 字节。

**不能上板。** 留白不是整片默认配置。还缺边界之外的互连、器件强制写入、I/O 组约束、完整帧与加载命令和可签核的时间模型。没有采用预实现外围，也没有从空白位推断所选封装的可达性。

## 实测：八种布线、十六份不同的配置

2027-01-01 · [Actions 53199220489](https://github.com/DreamZora/xumi/actions/runs/53199220489/job/164742230534) · Ubuntu 26.04 x86-64、Rust 1.99.0、Xumi 0.1.0-alpha.1 release，[受测修订 689f8730](https://github.com/DreamZora/xumi/tree/689f8730367f6bebb9ce6334152b97a572ae93ca06aac30f08786250c831c3b9)。

[源级解释](../experiments/stage194/targets/xc7-transfer/evidence/53199220489/xc7-window.json#L489-L503)每版均通过 256 组输入。在同一份器件声明上换片内导体，实测 X0.A 和 X1.A 均能连到另一侧 A、B 的第三脚，X0.D 和 X1.D 则均能连到另一侧 C、D 的第三脚。每组换两版真值、三个种子 1/7/41，加一份最终撤回。每项以原声明和交接包分别生产，故[49 组配对结果](../experiments/stage194/targets/xc7-transfer/evidence/53199220489/xc7-window.json#L520-L1746)共 98 份实交帧数据。两条路径的网表、布局和帧均逐字节一致，换种子不改帧内容。

[独立读回](../experiments/stage194/targets/xc7_transfer.py)逐份检查 20 帧 ECC、两帧填充和 1,152 条上游 IMUX 选择条件，恢复两张表并穷举 256 × 8 组电平，再对账生产结果。示例的 X0.A 真值由 `fffffffffffffeff` 变成 `fffffffffffffdff`，X1.A 保持 `6060606060606060`。以下读数来自种子 1 的原件，字值为十六进制：

| 帧地址 | 字 51，CODE 8 → 9 | 字 50（ECC），CODE 8 → 9 |
| --- | --- | --- |
| 0x00400122 | 0000ffff → 00007fff | 00000000 → 000019cf |
| 0x00400123 | 00007fff → 0000ffff | 000019cf → 00000000 |

- **修好校验仍须检出故障。** 逐次翻转两表 128 个真值位和所选开关 5 位，重新计算 ECC。[133 次破坏](../experiments/stage194/targets/xc7-transfer/evidence/53199220489/xc7-window.json#L1747-L2679)分别导致输出错误和找不到有效开关。例如只翻接收表第 63 行时，首差在第 3 行且三个空脚都取 1；如果把空脚全接零就会漏检。
- **合法编码也可能接错。** [定向错误](../experiments/stage194/targets/xc7-transfer/evidence/53199220489/xc7-window.json#L68-L98)分别检出截短、尾部污染、ECC 不符、漏清位、错接窗外 LOGIC_OUTS_L0 和第 33 行误用旧表。生产侧另拒绝 X0.A → X1.C、错绑 CPG236 和缺场景却指定时序三级；撤回后两种入口均恢复原字节。
- **时序缺口。** 示例的 12 条边、18 条单元弧均缺适用延迟。三组输入到输出的路径均为缺项，`timing=not_verified`。本轮没有完整芯片读回或硬件验证。

[归档](../experiments/stage194/targets/xc7-transfer/evidence/53199220489/deliveries.tar.xz)保留源级输入、每次命令、进程结果和交付物。可从仓库根直接查种子 1 第一组的帧 0x00400122 和 0x00400123：

```sh
archive=experiments/stage194/targets/xc7-transfer/evidence/53199220489/deliveries.tar.xz
for code in 8 9; do
    for offset in 7472 7876; do
        tar -xOJf "$archive" "xc7-transfer/0-$code-1-direct/work/out/image.bit" |
            od -An -tx1 -j "$offset" -N 8
    done
done
```
