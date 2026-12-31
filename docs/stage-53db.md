# 53db　UP5K 乘法器组合路径与寄存器边界

**固定原布线时，51 的两组硬乘法器都违反 50 MHz 建立时间。** 独立的 nextpnr 补丁让布局布线也能利用这组延迟，重新布线后两组通过。该判断限于公开 UP5K 模型、指定种子和同步数据路径。[52T](stage-52coverage.md) 的原版工具确实缺少这些路径，旧归档保留。

## 原因和处理

- 本机 IceStorm 的 `timings_up5k.txt` 与[上游原始文件](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/timings_up5k.txt) 摘要相同。库按[具体乘法配置](https://github.com/YosysHQ/icestorm/blob/3e2956fe3bb7d216d3e796a3ad5e8e122b7ae1a7/icefuzz/make_dsp.py#L19-L31)保存了组合延迟和部分模式的时钟边界。这里的 8×8 和 16×16 是原语工作模式，工程中始终只有 8 位输入、16 位输出。
- [nextpnr 0.9 的数据库生成器](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/chipdb.py#L1035-L1041) 没有导入 MAC16。其[端口分类](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1022-L1031)一律按寄存器处理。组合模式没有时钟连接，自然没有贯通路径。注册模式虽能输出频率，[缺失的时钟到输出延迟与建立时间](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1189-L1200)却会落到 100 ps 占位值。上游 [main 的对应分支](https://github.com/YosysHQ/nextpnr/blob/1d2a49346db65bf8dbf1214d7a60606c9fd3c002/ice40/arch.cc#L1036-L1045) 在本轮查阅时也未区分组合模式。
- [生成器](../experiments/stage53db/library.py)校验源文件摘要，从器件库提取十组同符号纯乘法模式。[补丁](../experiments/stage53db/up5k.patch)核对全部 25 个配置位和时钟极性，用精确匹配的表向布局器、布线器、时序分析和 SDF 导出提供数据。两种宽度的单个符号配置分别有 408、792 条 A/B 到 O 的物理弧，包含数学依赖之外的 B 奇数位到前一输出位。保留这些弧，逐脚核对。未给出的弧不补零。负沿、混合符号、参数含未知位、缺时钟和另一器件 UP3K 五项实测均拒绝。
- 仍使用原版 [UP5K 逻辑单元时序模型](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/arch.cc#L1114-L1138)，其中寄存器数据脚建立时间来自 LUT 延迟减 50 ps，保持时间设为 0。这里没有补齐器件角、保持、外部接口、复位恢复和物理签核。实验不改变 Xumi、默认工具、系统文件或原始数据库。

## 固定布线与重新实现

采用 UP5K-SG48，50 MHz，种子 41，自动分配 IO。先用原版 0.9-3 生成布线，再从原始 `routed.json` 用补丁版跳过打包和布局，运行布线器以触发时序分析。要求 ASC 逐字节相同，SDF 全部互连也相同。直接指定 `--no-route` 会跳过时序分析。最后让补丁版从映射网表重新布局布线，未强制 DSP 或寄存器位置。两份原始 16×16 组合模式的 ASC 均复现 [51 的归档](../experiments/stage51timing/results.json)。

| BYPASS 组合模式 | 低 16 位有效路径 | 原布线周期 ps | 原布线裕量 ps | 重新布局布线周期 ps | 新裕量 ps |
| --- | ---: | ---: | ---: | ---: | ---: |
| 16×16 无符号 | 204 | 22,087 | −2,087 | 15,630 | +4,370 |
| 16×16 补码 | 280 | 21,538 | −1,538 | 15,709 | +4,291 |
| 8×8 无符号 | 204 | 20,339 | −339 | 13,522 | +6,478 |
| 8×8 补码 | 204 | 20,339 | −339 | 13,522 | +6,478 |

[逐脚核对](../experiments/stage53db/audit.py)先按布线后的实际端口检查导出弧，再从 SDF 加上发起时钟插入延迟、时钟到输出、互连和 DSP 弧，核对每个详细到达时间。最后加上捕获寄存器建立时间，扣除捕获时钟插入延迟。16×16 补码会把符号位送入多个高位脚，故多出 76 条有效路径。表中采用与 nextpnr 0.9 一致的做法，将上升下降较大的慢角延迟截断至整数 ps。归档另列单独将 DSP 弧向上取整的 `ceil_ps`，最多多 1 ps，未变更判决。另见[原版工具独立复算与固定布局](../experiments/stage53dsp/README.md)。

## 寄存器模式的可见范围

16×16 的 IM_BYPASS 与 ALL_PIPELINE 分别增加 2、3 拍，8×8 的 ALL_PIPELINE 增加 2 拍。每种分别测无符号与补码。每个有效数据输入取两种变化方向的最差 SETUP 和 HOLD 并向上取整，保留负建立时间。逐脚核对导出的 SETUPHOLD 和 CLK 到 O。原布线的最差外部边界为 6,158 ps 或 6,305 ps。六组均缺内部寄存器间路径和最小周期，补丁显式警告，归档标为 `boundary_only`。不得用这个边界数字判断整颗 DSP 能否工作在 50 MHz。

[厂商数据手册第 4.20 节表 4.17](https://www.latticesemi.com/api/document/download?id=51968#page=35)对有符号 8×8 和 16×16 旁路乘法给出了 50 MHz 上限。[技术库配置表 7.21](https://www.latticesemi.com/-/media/LatticeSemi/Documents/TechnicalBriefs/FPGA-TN-02026-3-3-iCE40-Technology-Library.ashx?document_id=52206#page=131)定义不同寄存器组合。频率表没有按这些配置逐项给出内部寄存器之间的延迟，也没有列无符号配置。不得从该表反推内部弧，或把典型电路性能作为最小周期。后续 [53d](stage-53dsp.md) 对有符号组合旁路另查手册上限。

十个配置各用 Icarus 与固定 Yosys 模型对照 65,536 对输入。16×16 组合模式使用原 Xumi 直出字级 RTLIL 的映射，另外八组是为检验器件模式而修改的目标网表。注册试验内部使能常开、保持与复位控制固定，按新增延迟填充、排空。该数字回放验证映射后乘积和流水延迟，不代表已在 Xumi 增加自动流水、复位时清空在途数据或厂商原语语义。

[预登记](../experiments/stage53db/README.md) `ca0f080`，隔离构建 `e66c428`，[十组结果与五项反例](../experiments/stage53db/results.json) `0872660`。两次完整运行的归档一致。
