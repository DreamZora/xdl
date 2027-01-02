# 194 · 同样的输入函数，换物理脚时有没有查错时序

2027-01-02 UTC，以 `6b93cfcc` 为起点。沿用[四焊球和输出使能](xc7-io-plan.md)与[原始 11 个空值](xc7-io/evidence/53242211922/report.json)，只审计同次运行中的实际 FDRI。不是新的器件包或保留题。

## 预期与边界

- 再从状态位读出 10 个正常交付及 `force-swap`，逐稿查物理输入、O6、输出和接地使能四段。无约束稿 K17 接 A3，强制换位后 K17 接 A5；交换时不能按逻辑名沿用原时延。M18 比 M19 多一段 NR1；改逻辑不移动同一接线的弧。撤回应恢复原时序来源。
- [X-Ray DB 0a0added](https://github.com/f4pga/prjxray-db/tree/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7) 的 41 个 PIP 逐个覆盖，外加独立的 A3 与 A5 到 O6 的站内弧。原 11 处均应是 `always`、非伪、单向、`is_pass_transistor=1`，正向记录为 `res="0.000", delay=null`；按输入、逻辑、输出、使能分类为 4、3、2、2。常通不是零延迟。另有明确全零时延的 OQ、TQ 到 I/O 导线，必须保留。
- 四列顺序为快角最小、最大、慢角最小、最大。单位 ps。按实物接收脚查 [A3 与 A5](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/tile_type_CLBLL_L.json)，应分别为 `107/133/278/344` 和 `33/42/91/112`。从 [SDF](https://github.com/f4pga/prjxray-db/blob/0a0addedd73e7e4139d52a6d8db4258763e0f1f3/artix7/timings/CLBLL_L.sdf) 只读 SLICEL/A6LUT 的 A3、A5 到 O6，两项均为 `45/56/100/124`，与伪 PIP 比对，不能累加两次。T1→TQ 的使能与 D1→OQ 的数据不同，不能以数据代换。
- 核对 EE2 两行和 WW2 返回的八段同导体别名；CMT_FIFO、CMT_TOP、VBRK 三处给出原始 R 和 C，每条线合计 `647.130` 和 `45.754`。五个空项保留。分开列出逐段已知固有时延小计和这三项在 X-Ray 模型中的贡献，不计空项，不推整线 RC 或端到端结果。
- [AMD DS181 v1.27.1 表 17](https://docs.amd.com/api/khub/documents/iAkxxTOk96ANLJqYf2hgrQ/content#page=17) 的 −1、1.0 V、LVCMOS33_S4 用于焊盘边界参考。表 21、22、27 对照直通、输出与 LUT 的物理职能。没有明确的 −1 逐线早晚数据、外部负载与板级预算，不以单值填空，不将本次检查计入时序签核。

## 已知风险和否定对照

- [X-Ray #833](https://github.com/f4pga/prjxray/issues/833) 的 SDF 时间缩放在 [#835](https://github.com/f4pga/prjxray/pull/835/files) 修过；按[锁定版本的写入次序](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/makesdf.py#L28-L66)查表，改回 1 ps 或改错一条弧须拒绝。
- [X-Ray #1706](https://github.com/f4pga/prjxray/issues/1706) 指出文档单位矛盾。按[读取实现](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/tile.py#L147-L186)各将 R、C 除以 1000，再按[集总 π 模型](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/prjxray/timing.py#L390-L444)只算有记录的贡献。删掉 VBRK 记录须拒绝。不得直接套用[上游工作表针对 LV 的特殊处理](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/create_timing_worksheet_db.py#L137-L171)。
- 把常通弧空值改成全零、把 A5 的接收弧换成 A3、给同一张表套用原接线、以 T 代 D 均须由实际字段或对应分段的小计揭露。恢复每份原始输入后核对整组来源、已知值及缺口不变。对照[上游故障清单](../../../docs/studies/pir-regressions.md)，本项不以反解成功证明时序数据完整。
