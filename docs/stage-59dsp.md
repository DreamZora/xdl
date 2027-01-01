# 59　UP5K 硬乘法流水的内部覆盖和等拍对照

**六种带寄存器的 DSP 配置仍缺少可靠的内部延迟。** 对固定的 8 位全积实验，如果工程需要额外两拍或三拍，已有一条可核对全部同步数据建立路径的实现。选同宽度的组合旁路 DSP，将乘积延迟移到普通逻辑单元，再按原规定拍数交付。六组重新布线后均在 20 ns 内，增加 32 或 48 个外部触发器。保留原一拍需求时，见[原版固定近邻或带时序数据的自动布局](stage-54dsp.md#为什么原版自动布局未达标)。

[预登记](../experiments/stage59dsp/README.md) `bd4d3280`、[数字对照](../experiments/stage59dsp/replay.py) `b9370b98`、[内部依赖](../experiments/stage59dsp/internal.py) `94afeee8`、[逐脚验证与归档](../experiments/stage59dsp/results.json) `33ed13e1`。实验从 [Product](../experiments/stage51timing/Product.xum) 的映射网表显式改造两份物理实现，二者拍数相同，都比原 Xumi 多两拍或三拍。编译器不会自行增加寄存器或改动用户工程的时序。

## 内部为什么仍不能确认频率

[Lattice 数据手册 2.4 第 4.20 节表 4.17](https://www.latticesemi.com/api/document/download?id=51968#page=35)只列有符号 8×8 与 16×16 旁路流水寄存器时的 50 MHz 上限。[DSP 使用指南 1.2 第 4～5 页](https://www.latticesemi.com/api/document/download?id=50669#page=4)说明寄存器的位置及流水用途。[技术库 3.3 表 7.21](https://www.latticesemi.com/-/media/LatticeSemi/Documents/TechnicalBriefs/FPGA-TN-02026-3-3-iCE40-Technology-Library.ashx?document_id=52206#page=131)给出配置。这些资料没有列出本次六组寄存器配置分别对应的内部级间延迟。即使某种配置适用频率上限，也不能由它反算内部弧。另有[工具使用者报告](https://www.reddit.com/r/FPGA/comments/1lgirfg/)启用流水后无法查询级间路径，提示了要复现的问题，不能作为时序值。

[IceStorm UP5K 表](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_up5k.txt)的六组原始记录各 349 行。逐一核对 SETUP、HOLD 各 148 行，RECOVERY 和 REMOVAL 各 8 行，IOPATH 37 行。其中 35 行由时钟发起，另两行是加减控制至进位输出。没有 PERIOD、内部寄存器节点或内部路径。引脚时序还覆盖闲置的控制和复位接口，不能将这些行计作内部乘法数据路径。复核[上游收集器](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings.py#L225-L246)时看到它按配置归档 TIMINGCHECK 的各项记录。结论限定于已核对的库和资料。

为找出缺少哪一段，分别将实际网表的参数、常量和数据脚连接带入锁定的 Yosys `cells_sim.v`。展开数字模型、去掉不影响结果的分支，沿低 16 位捕获逐位回到前一级触发器。下表的数量按每个配置中的源和目标寄存器组去重，属于数字模型依赖。它们不是器件的物理逐位弧数，数字模型寄存器名也不能直接充当硅片端点。

| 寄存器配置 | 可观察的内部寄存器组 | 缺延迟组对 | 已知边界最慢值，ps |
| --- | --- | ---: | ---: |
| 8×8 ALL_PIPELINE，无符号或补码 | rA、rB → rG | 每组 2 | 各 6,088 |
| 16×16 IM_BYPASS，无符号或补码 | rA、rB → rH | 每组 2 | 5,616 / 5,674 |
| 16×16 ALL_PIPELINE，无符号 | rA、rB → rG → rH | 3 | 5,616 |
| 16×16 ALL_PIPELINE，补码 | rA、rB → rG、rJ、rK → rH | 9 | 5,674 |

补码输入在 16×16 模式下扩展符号位，两个交叉部分积能影响低 16 位。无符号时高位为零。各组实际布线的 ASC 摘要和边界检查与 [53db 的重新布线](stage-53db.md#寄存器模式的可见范围)一致，共 224 条同步数据边界路径。表中对 DSP 弧向上取整。全部六组的内部最小周期保持 `null`，同步数据时序标为 `uncovered`。仅当取得与具体配置、极性、器件和工作条件匹配的内部时序数据，才能补算对应项。

## 等拍数的外部寄存器

两边均为 UP5K-SG48、种子 41、50 MHz，输入和最终输出保留原来的同步高有效复位。内部版的输入与各级寄存器使能常开，内部复位不活动。故[外移实现](../experiments/stage59dsp/route.py)把无复位延迟级放在组合乘积与最终输出寄存器之间。每拍接收一项，额外两级时第 n 沿输入在第 n+3 沿后可见，三级为 n+4。中途复位只清空输入采样和当拍可见的结果，其他在途项会继续前进。这个行为不适用于需要复位时冲刷整条流水线的接口。

| 对照的内部模式 | 符号 | 外移级数 | 布线后 LC 总数 | 乘法 / 直接寄存器路径 | 最慢建立路径，ps | 裕量，ps |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 8×8 ALL_PIPELINE | 无符号 | 2 | 66 | 204 / 32 | 14,393 | +5,607 |
| 8×8 ALL_PIPELINE | 补码 | 2 | 66 | 204 / 32 | 14,393 | +5,607 |
| 16×16 IM_BYPASS | 无符号 | 2 | 66 | 204 / 32 | 16,479 | +3,521 |
| 16×16 IM_BYPASS | 补码 | 2 | 65 | 280 / 32 | 16,048 | +3,952 |
| 16×16 ALL_PIPELINE | 无符号 | 3 | 82 | 204 / 48 | 16,397 | +3,603 |
| 16×16 ALL_PIPELINE | 补码 | 3 | 81 | 280 / 48 | 15,710 | +4,290 |

内部版每组占 34 个 LC。外移版每级增加 16 个 DFF，16×16 补码组合模式还少一个常量单元，实际增加 31～48 个 LC。每组仍用一个硬乘法器、两个全局缓冲和 34 个 I/O。[逐路径核验](../experiments/stage59dsp/external.py)从真实引脚检查位序、时钟、复位和每一段延迟级。按锁定模式核对 SDF 中每条硬块弧，加时钟插入差、时钟到输出、实际连线及捕获建立时间。1,376 条乘法路径与 224 条附加寄存器路径共覆盖 320 个捕获端点。对照 nextpnr 的逐端点到达与临界路径使用相同整数截断，表中按 DSP 弧向上取整，最多多 1 ps。

这些结果只覆盖指定配置、布线和同步数据建立检查。补码旁路另守手册 50 MHz 上限，不能据剩余裕量提高目标频率。无符号仅按器件库建模。未完成保持、外部接口、复位路径、全部器件角、实板或硅片签核。

## 数字模型与反例

[测试台](../experiments/stage59dsp/bench.v)每组分别回放内部和外移的映射网表与布线后连接，六组共 24 路。按 [53io](stage-53io.md) 使用 Icarus Verilog-2005，保持原始模型，布线后先检查标量引脚、常量来源与时钟再恢复向量。每路 65,567 拍，196,702 个观察点。覆盖 65,536 对操作数、沿前沿后、下降沿、单拍与连续复位及不跨上升沿的复位脉冲。初始复位保持五拍，未据此宣称无初始复位的上电状态一致。数字回放不回标时延。

减掉一级，用两级外移网表回放三级预期，第 9 拍沿后应为 0000，实际为 1ee1。结构检查另行拒绝错拍的复位位置、输出两位互换和删除一条 DSP 弧。

## 复测

离线回归仅需 Python 3.11+。重新布局需按 [53db 环境](../experiments/stage53db/README.md#复测)准备固定版 IceStorm、隔离构建的 nextpnr、Yosys 0.52 和 Icarus 12。模型目录取 `XUMI_ICE_ROOT` 下的 `share/yosys/ice40/cells_sim.v`，默认前缀为 `/usr`。从仓库根执行，输出目录须尚未创建。

```sh
python3 -m unittest discover -s experiments/stage59dsp -t .
cargo build --release --locked --bin xumi
ice=.worktrees/upstream/icestorm-3e2956fe
work=$(mktemp -d)
python3 -m experiments.stage59dsp --compiler target/release/xumi \
    --icestorm "$ice" --patched ".tools/nextpnr-up5k-0.9/bin/nextpnr-ice40" \
    --out "$work/replay" --compare
```

每个模式下的 `internal` 和 `external` 保留网表、SDF、原始报告与回放产物。外移版的 `checks.json` 列出每条计算结果。两次完整运行一致。跨构建比对只允许 Xumi 与隔离布线器程序本身的摘要变化，其余观测必须一致。
