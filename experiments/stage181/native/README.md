# 由 GateMate 镜像独立复原电路

[原生追加预登记](../../through183/README.md#原生位流追加登记) · [数据包验证范围](../../fabric/gm/README.md) · [原始行为与反例](../README.md)。原生公开样例使用相同器件、引脚、设计与种子。报告必须区分原生镜像和外部参考实现。

- 生产：在无仓库、外部工具和脚本的独立环境，仅交付 `xumi`、电路、器件纯数据及引脚。用 seed 1、7、41 各自交付 `image.bit`、`circuit.json`、`layout.json`、`report.json`。
- 恢复：只把 `image.bit`、端口约定、已审阅测试台和独立工具交给另一端。用 Peppercorn 1.15 原始导线定义与解码结果还原路径、真值、时钟、引脚、存储副作用。严禁查看生产网表、选择的路径、布线报告或自制设备包决定行为。另按物理地址拆出位数组，对照生产图检查资源、实际开关和合法驱动。三种子分别要求计数器 24 拍和 RAM 4,125 拍正确；不得仅检查文件头或字节往返。
- 故障：交换计数器低两位端点后新约束应通过，原约束应在首次计数后拒绝。改成每拍加 3，同一输入的新预期应通过，原预期必须失败。翻转首个 RAM 字低位，旧预期应在首次读取后拒绝。错误封装、普通引脚代替全局时钟、损坏镜像均应拒绝。还原后再次生成原始镜像并复演。保持、外部时序与电气行为不计通过，无需板卡。

## 运行与复核

```bash
bash experiments/stage181/native/check.sh "$XUMI" "$DATA_ROOT" "$OUT"
```

从仓库根运行。`$OUT` 为新目录，`$DATA_ROOT/ccgm1a1-fbga324` 只含两个器件数据文件。Linux CI 按[制包与参考输入](../../../.github/targets/data.sh)准备固定版本的 gmunpack、[原始器件连接和配置定义](https://github.com/YosysHQ/prjpeppercorn/tree/c9fbd13c7d671a41285d2cc176842a601611ea3e)、单元模型及其许可。测试读取[计数器](pulse_count.pins.json)和[掩码 RAM](masked_bank.pins.json)的引脚表，先逐项对照各自 CCF，再进入[隔离生产](../../stage175/native/run.py)。

1. 查看 `$OUT/<design>/<seed>/report.json`，核对实际器件、封装、资源和约束。生产程序不启动第三方工具；`timing=not_verified`。
2. 宿主交叉验收器在独立目录 `check-<seed>/` 只接收镜像、引脚和测试台。gmunpack 核对命令 CRC，[从设置找驱动](connect.py)先查每个 GPIO、IOSEL 和全局时钟，再逆向追踪输入选择器、大小交换盒、长线使能和反相；禁止错误极性或无源路径。[恢复物理半树和触发器](cpe.py)分列逻辑 LUT、寄存器透传与桥接 LUT。[存储适配](ram.py)直接从位流恢复地址、数据、掩码、时钟和 20,480 个初值位。查看 `decoded.txt`、`replay.v`、`replay.log` 及 `observations.json`。
3. 行为核对后，另用[独立帧读取器](frames.py)将镜像还原为全局配置位，送到[物理连接审计器](../../stage175/native/layout.py)。这一步才读实现器的网表、布局和开关数据，核对占用、驱动、短接、位置和全部配置位，不能反向生成测试预期。
4. 切换全局时钟到 `IO_SB_A7` 并复查真实驱动，交换掩码低两位后用旧引脚表定位第 2,050 号周期的第一次非空写。显式全零初值另测：gmunpack 省略全零块，仅在实际命令含完整的 5,120 字节 FRAM 载荷时接受；缺少载荷不能按默认零处理。
5. `$OUT/<design>/summary.json` 保存变更前、变更后和还原后的复验。查看 `$OUT/result.json` 中的失败项；只有两组都正确才会返回成功。
