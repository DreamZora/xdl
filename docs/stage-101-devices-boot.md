# 第 101 阶段　四种输出启动同一套 HX8K 固件

## 验收判据

沿用[首次启动 RAM 验证](verified-system.md)的 HX8K-CT256、种子 41、25 MHz、原始器件模型和[固定引脚](../experiments/verified_system/board.pcf)。冻结输入为 [Board](../experiments/verified_system/Board.xdl)、[Fabric](../experiments/verified_system/Fabric.xdl)、RV32I 核与 APB GPIO。[两次启动的独立预期](../experiments/verified_system/oracle.py)来自 20 条固定机器字的执行和总线协议。第 1 次启动停机时灯值为 6，复位后保留 RAM，第 2 次为 119。

1. 重新汇编固件，验证独立机器字、312 拍解释结果与四份生成文件的实际源码映射。双 RTL 各以独立语言模式解析、仿真。字级与门级 RTLIL 从文件直接读入 Yosys。
2. 每种输出分别通用综合和 `synth_ice40 -nocarry` 映射，记录逻辑及寄存器开销。通用网表、映射、布线及回读按[独立引脚顺序](../experiments/verified_system/check.py)核对每路 623 个采样点，拒绝漏拍和未知位。分开记录数字结果与同域建立估计。
3. 映射、布线、回读均应保留两块 256×16 上升沿硬 RAM 及 8,192 个初始位。仅翻转低半字 `INIT_E[0]`，重打包并解码后第 37 拍沿后应首次偏离，读回复 `0x609ba7d4` 变为 `0x609ba7d5`。按故障判据检查全轨迹。再次翻转后原始位流和所有引脚必须恢复。
4. 保留 Verilog 默认进位路径作负对照。已知布线模型在 X11/Y15/lc4 进位输入悬空，第 22 拍沿后地址和片选变为未知。复现该故障不计入正常路径通过。
