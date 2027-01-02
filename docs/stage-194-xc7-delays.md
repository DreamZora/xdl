# XC7A35T：A3、A5 接收时间不同，常通也不能直接填零

在[四焊球电路](stage-194-xc7-bank.md#两个真实输入焊球和两种输出去向)里，K17 可以接同一张表的 A3 或 A5。**只看 LUT 的固有延时，两个脚完全一样；查到物理输入脚，慢角最大值相差 232 ps。** 因此必须使用实际接线，而不能在技术映射时就按逻辑输入编号冻结时序。这个差值不包括走线和电气负载，不能当成板上的提速。

## 十一项空值来自哪里

[原始 FDRI 对照](../experiments/stage194/targets/xc7-io/evidence/53242211922/report.json)的 41 个有向连接包含 11 个没有四列固有延时的 PIP。按 [LIOI3](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_LIOI3.json) 与 [CLBLL_L](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_CLBLL_L.json) 原始表，它们都是单向、非伪的传输开关，连接标记为常通，电阻字段为 `0.000`，`delay` 为 `null`。没有找到能直接代替这些空值的独立四列数据。

| 经过的位置 | 原表空值个数 | 相邻但不同的时序记录 |
| --- | ---: | --- |
| K17、L17 的 IBUF→I→ILOGIC.D | 4 | 两个 ILOGIC 的 D→O 直通 |
| IMUX0→A3、IMUX9→A5、A→LOGIC_OUTS8 | 3 | 两个接收脚和 A6LUT 到 O6 的功能弧 |
| IMUX34→OLOGIC.D1 | 2 | D1→OQ 数据 |
| IMUX15→OLOGIC.T1 | 2 | T1→TQ 使能 |

两种输出只能择一，因此一份交付包含 9 个这样的空值。相反，两个位置上的 OQ→O 与 TQ→T 都显式写了四个零。[读取实现](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/tile.py#L152-L186)保留没有固有时延的情况；[时序模型](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/timing.py#L525-L585)让下游电容继续影响上游，不能把传输开关当成隔离缓冲。

## 从输入脚追到输出脚

下表读取同版 X-Ray 数据。单位 ps，列顺序取自[四列转换](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/timing.py#L171-L195)。

| 记录 | 快角最小 | 快角最大 | 慢角最小 | 慢角最大 |
| --- | ---: | ---: | ---: | ---: |
| A3 接收脚 | 107 | 133 | 278 | 344 |
| A5 接收脚 | 33 | 42 | 91 | 112 |
| A3 或 A5 → O6 | 45 | 56 | 100 | 124 |
| ILOGIC D → O | 47 | 54 | 112 | 129 |
| OLOGIC D1 → OQ | 100 | 331 | 999 | 1156 |
| OLOGIC T1 → TQ | 350 | 403 | 958 | 1102 |

- A3、A5 的接收时间是查表前的站点输入时间。查表本身按 [SDF 的 SLICEL/A6LUT](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/timings/CLBLL_L.sdf)与伪 PIP 核对，只计一次。同源的两个格式可以查出单位、脚序和重复计费问题，不能互作独立硅测依据。
- 跨列 EE2、WW2 分别有八个导线别名，其中 CMT_FIFO、CMT_TOP 和 VBRK 有 R/C 数值。按[原始换算与独立反例](../experiments/stage194/targets/xc7_delays.md)核对这三个字段对 π 模型的贡献。另五个空项和未覆盖的其他导线不纳入总计。已知固有时延和已知 RC 分开列示，不能作为整个网络的最大或最小时延。
- 这是 Artix-7 共用的瓦片时延表；[X-Ray 默认采集型号](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/settings/artix7.sh#L8-L15)为 `xc7a100tfgg676-1`。按 35T CPG236 −1 的料号、焊球、网格与配置对照路径，不等于获得该封装和速度级全部工作角的实测值。

## 厂商参考值的物理边界

[AMD DS181 v1.27.1 表 17](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=17)，−1、1.0 V 列：按题设单端 LVCMOS33、慢转换、4 mA，焊盘到 I 的 TIOPI 为 1.41 ns，O 到焊盘的 TIOOP 为 4.18 ns，T 到焊盘开始驱动的 TIOTP 为 4.20 ns。T 被接地，后者不是数据通路的一段。原始位表的某些模式由不同 I/O 标准共用，参考值依据电路声明，不能从配置倒推供电。

[表 21、22](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=23)给出的 ILOGIC 直通 TIDI 和 OLOGIC TODQ 分别为 0.13 和 1.16 ns；[表 27](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=28)的 TILO 最大值为 0.13 ns。它们与上表的功能弧范围相邻，不是另加的三段导线。不能用这些单值替代空开关、不同的工作角或[实际板级负载](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=21)。[表 49](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=48)的 48 ps 是该器件封装偏斜，不能分配给单个焊球作传输时延。

## Actions 复查

手动运行 `validation=pir`。在[四焊球交付](../experiments/stage194/targets/xc7-io/README.md)后，用同次运行、同提交下的原件调用：

```sh
p="$RUNNER_TEMP/hardware/xc7-io"
python3 -B -m experiments.stage194.targets.xc7_delays "$p" "$p/delays.json"
```

[读取器](../experiments/stage194/targets/xc7_delays.py)再次从原始镜像的实际选择位和真值确定端点。依次查 `deliveries` 的四段引用、`segments` 内逐跳顺序与缺口，再按同名键查 `site_pins`、`pips` 和 `crossings`。先以 `direct` 与 `force-swap` 核对 K17 的接收脚，再以 `K17-M19` 与 `K17-M18` 核对返回通路。检查成功只表示这些来源与交付匹配，`timing` 仍为 `not_verified`。

[Actions 53250074575](https://github.com/DreamZora/xumi/actions/runs/53250074575/job/164905079612) 用 `33355076` 从[实际载荷](../experiments/stage194/targets/xc7-io/evidence/53250074575/original.tar.xz)恢复 11 份接线。[逐段结果](../experiments/stage194/targets/xc7-io/evidence/53250074575/delays.json)包含 43 条开关和功能弧、23 个站点脚。K17 换脚后，读取的接收弧由 A3 改成 A5，O6 至 M19 及使能段不变。两条输入线与返回线的已知 RC 项分别贡献 83.16、84.47、84.55 ps。错脚、SDF 单位、错误功能弧、空值填零、删除 VBRK、用使能代替数据均被检出，恢复后各段与原稿一致。原先 11 处空值均已定位，仍缺逐项物理依据。
