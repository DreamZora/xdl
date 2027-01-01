# 从 Xumi 原生位流独立回读 iCE40

按[预登记](plan.md)复验三款器件，不需要板卡。GitHub Actions 的目标任务在 Ubuntu 26.04 x86-64 准备 [iCE40 数据包](../../fabric/ice/README.md)及独立解码工具。传入三个绝对路径，输出目录必须不存在：

```sh
bash experiments/stage175/native/check.sh "$XUMI" "$DATA_ROOT" "$OUT"
```

1. [隔离生产](run.py)。bubblewrap 不挂载仓库、Python 或 EDA。每次只有单个 Xumi、运行库、约束及对应电路输入、只读的 `device.json` 与 `switches.bin`，外加空输出目录。计数器、HX1K 的 RAM 和 UP5K 的查表乘法都从源文件启动；HX8K 层次工程从清单选 `split`。新设计用独立进程生成，不能读同题旧结果。
2. [独立解码](verify.py)。只把 `image.bit` 交给参考进程。IceStorm 的 `iceunpack` 与 `icebox_vlog` 从配置位重建线网。先对照公开的芯片与封装表检查引脚、输入使能、模式和全局钟，再接入接口。Icarus 要求将输出寄存器的声明并入端口表，保持初值与逻辑不变。Yosys 只检查该解码电路的驱动和组合环，不作综合或物理实现。
3. [行为回放](check.py)。逐沿检查外部引脚。带 RAM 时还检查[每拍存储字与写入引脚](ram_probe.v)，包括复位、读旧和低有效掩码。原生 RAM 使用直接位序，上升沿读并锁存写请求，下降沿写。逐个检查写侧寄存器；上升后故意反转数据、使能和复位，另让主钟停在高电平 80 ns。每个半周期和停钟期间都核对存储字。[负沿判定](ram.py)依据实际时钟线和解包位；UP5K 的旧解码器把读写时钟反相位交换时，按[物理坐标核对结果](../../../docs/stage-175.md#回读必须从镜像开始)纠正解码。UP5K 的 IceStorm 工具只跟踪 DSP 的输入；[读回补充](dsp.py)按公开资料核对配置位、输入与输出所在导线，使用原始 Yosys `SB_MAC16` 数字模型，仅覆盖该无符号组合乘法配置。
4. [独立核对交付](layout.py)。对照镜像读回的实际站点，按公开协议核对生产方给出的电路、放置和路由。交付报告不参与恢复数字行为。镜像不变时，篡改内部单元名、布局、器件版本和开关延迟均须拒绝，逐项恢复。改变逻辑、封装、引脚或时钟、混入旧镜像、篡改 RAM 数据与掩码、修改 DSP 模式，分别验证拒绝与恢复。

查看 `$OUT/summary.json` 的 `failed` 以及每组 `seeds`、`faults` 和 `failures`。原件在 `$OUT/<part>/{counter,workload}/{1,7,41}/native`；同级 `reference` 保存解码配置、原始和可执行 Verilog、回放记录以及模型检查。参考端使用宿主 Python、IceStorm、Yosys 0.52、Icarus 12，不需要 nextpnr。[路径复算](../../fabric/timing.md)按 HX1K 25 MHz、HX8K 100 MHz 和 UP5K 20 MHz 另查建立估计、缺弧和半周期；保持与 I/O 未签核；烧写、上电和电气行为均为 `not_run`。
