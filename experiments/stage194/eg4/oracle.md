# YADAN 数字输入与拒绝条件

2027-01-01，基于 `f2976c1e` 预登记。两项是[第 194 阶段](../../../docs/roadmap.md#从算法改进到厂家对照)的公开输入。冻结后只换数据的迁移、第三轮保留题和第 197 阶段计时另验。

## 用什么判对错

- 核对 [YADAN 表 1.1](https://github.com/CSY-tvgo/YADAN-Docs/blob/e46b5c232f39bb280ff66d040222cb41744ed3d1/docs/source/chap1.md)和[原理图 v1.0.1 第 3 页](https://github.com/CSY-tvgo/YADAN-Docs/blob/e46b5c232f39bb280ff66d040222cb41744ed3d1/docs/source/attachments/Schematic_YADAN_v1_0_1_20211228_B.pdf)。`clk` 只接 P34（Bank 3），`key_n` 为按下拉低的 P50（Bank 5），`led` 是高亮的 P23（Bank 3，与排针 D13 共用）；`tx` 出 P52、`rx` 入 P54（Bank 5）。VCCIO 按图纸 3.3 V。P8 留作 DONE。
- 两顶层只有一个 24 MHz 时钟，每周期 125/3 ns。低有效按键异步断言复位，两级同步释放。每次松开后前两上升沿仍在复位，第三沿算工作拍 1；复位期间灯灭、TX 高。两套原生题都在时钟停高时重新按键，要求立即生效。
- [原 Blink](../../../examples/blink/compare/Blink.xum) 只给参数 `CLK_HZ=24000000`、`BLINK_HZ=2`。原电路同步高复位，按 [Blink.xumb](Blink.xumb) 对照。板级 [yadan_blink.xumb](yadan_blink.xumb) 另验外部复位。每 6,000,000 工作拍翻转，需 23 位计数；工作拍 5,999,999、6,000,000、12,000,000 分别灭、亮、灭。亮起后中断再验完整一周期。
- [yadan_monitor.xumb](yadan_monitor.xumb) 核对 38,400 baud、8N1、低位先发。每位 625 拍，从工作拍 24,001 起，每隔 24,000 拍发两个连续字节：从 0 开始的 8 位报告序号、该窗口同步后 RX 曾低为 `E1`，否则 `00`。首窗排除同步器尚未填满的两拍，后续窗口连续。按键中止当前帧并清掉排队数据。RX 平时为高，仅工作拍 47,998 拉低，经过两级后恰在第 48,000 拍被判定；字节依次为 `00 00 01 E1 02 00`，再打断下一起始位，恢复到 `00 00`。这是空闲线告警，不接收字符。数字单拍采样不承诺能捕捉物理窄脉冲。

## 只改一处，再恢复

每个故障由原稿独立派生。恢复后重新核原始输入。任何非预期故障、漏判、未触发、检查计数不符或未知输出都不通过。

| 只改一处 | 最早应发现的偏差 |
| --- | --- |
| 用 EG4A20NG88 替代 EG4S20NG88；同一芯片改为 BG256；板修订不符 | 身份检查拒绝；同 QFN88、帧长相同或逻辑相同均不足以放行 |
| 用另一 GCLK 脚 P35 作 Y1；改用另一按键 P51；灯改接保留 P8 或他脚；串口方向颠倒；缺脚、重用或错 Bank | 按板实际连接逐脚拒绝；不能只检查是否存在一般 GPIO |
| 主钟缺失；给 Blink 默认 50 MHz 并仍要求 24 MHz | 缺钟在 L0 报告中不可签收；频率冲突由 Xumi 报 `E_TIMING_CONFLICT` |
| 板级灯提前一拍；反相 | `after.led` 第 5,999,999 工作拍实为 1（tick 12,000,003）；反相在复位 tick 0 已错 |
| 让发送器每位多一拍；漏掉 RX 告警 | `after.tx` 第 29,626 工作拍应高却低（tick 59,257）；`E1` 的最低位在第 54,876 拍应高却低（tick 109,757） |

## 哪些风险只能在器件路径验

[Project Tang 1d8b3c90 的灯例](https://github.com/mmicko/prjtang/tree/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/minitests/led)对应 BG256 的 R3，恒零能通过这个例子，不能代替 QFN88 的引脚、翻转与复位检查。[型号表](https://github.com/mmicko/prjtang/blob/1d8b3c90aa2edb3fc53eec679f51a434a81a5cf4/devices.json#L18-L45)中两种 QFN88 的主帧数和宽度相同。[问题 #4](https://github.com/mmicko/prjtang/issues/4) 提醒区分物理行与帧；[#5](https://github.com/mmicko/prjtang/issues/5) 是历史可用性说明。涉及 TD 5.6 的 [#7](https://github.com/mmicko/prjtang/pull/7) 及数据库核对 [#8](https://github.com/mmicko/prjtang/pull/8) 未合入该修订，不能据此确认现用工具或芯片已验证。

按[上游反例登记](../../../docs/studies/pir-regressions.md)，有真实包后保留器件 ID 和帧长不变，删除实际使用的开关位映射或调换数据修订，必须拒绝发布，恢复后独立从字节重建相同接线和行为。没有这些数据时仍为未测，不用板级检查代替。
