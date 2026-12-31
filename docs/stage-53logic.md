# 53b　普通 Xumi 的一拍全积与进位链

**UP5K-SG48 上的 8×8 软逻辑可以在一拍内达到 50 MHz，但自由布局结果对种子很敏感。** 固定选定工程的内部 LC 位置后，再用 71～75 五个种子分别布线，四种配置均通过，最小内部建立裕量只有 45 ps。同一批种子自由布局时共 4/20 通过。

保留[阶段 51](stage-51timing.md)的接口和时序。输入直接进入 16 个触发器，输出来自另 16 个触发器。上升沿 n 采样，n+1 沿后给出完整结果。同步高复位清空状态并取消在途输入。可每拍接收和交付一对，目标时钟下为每秒 5,000 万对。未加流水级、DSP、存储器、重定时或时序例外。另见[原调用点保持不变的目标映射](stage-53place.md)与[允许增加两拍的工程方案](stage-52pipe.md)。

## 两种实现

参考[基 4 Booth 乘法器的编码与部分积组织](https://www.sciencedirect.com/science/article/pii/S0045790624001459)，在普通 Xumi 中显式构造四个基 4 数位。第 i 位取 `y[2i-1] + y[2i] − 2·y[2i+1]`，最低组缺位补零。每行选择 0、x、2x，负行通过取反和独立加一实现。无符号输入还需补回 `y[7]·x·256`。两份顶层均支持 `MODE=1` 无符号、`MODE=2` 补码，默认无符号。

- [folded](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage53logic/folded/Product.xdl) 把每行的加一折入最低位。最低位为原幅值的最低位，进位为该位等于零且需要取反，分别置于后续行的 1、3、5、7 位。先压缩 0、1、3 行，再将和与 2、4 行压缩，最后把三行压为两行相加。
- [explicit](https://github.com/DreamZora/xumi/blob/612db20c4a040b8078845cdc2399c5bb83d36a22a62a5f0c1e3da98d6d652c89/examples/stage53logic/explicit/Product.xdl) 保留取反后的最低位，修正量放在 0、2、4、6 位。先压缩 0、3、4 行，再将移位后的进位与 1、2 行压缩，最后相加三项。

两种写法都以一个取反的符号位替换符号扩展的长尾。四个符号位分别位于 11、11、13、15 位，增加的固定值合计 0xb000，所以加 0x5000 在 16 位内抵消。补码的第 15 位可由输入异号且均非零直接确定，正积中仅 `(−128)×(−128)` 达到 2¹⁴，负积均大于 −2¹⁴。因此第 14 位为负号或该边界，末级进位只需给出低 14 位。

## 种子 41 的工程取舍

先使用 Yosys 0.52 `synth_ice40 -device u -top Product` 和 nextpnr-ice40 0.9-3 默认布局。沿用阶段 51，字级 RTLIL 关闭 DSP，直接门级 RTLIL 保留 `-dsp`，实际均未映射硬块。保留统一 20 ns 预算，不使用 `--timing-allow-fail`。每项检查真实退出码和详细报告。下表每格为报告频率 MHz / 布线后 LC。

| 结构 | 无符号字级 | 补码字级 | 无符号原始门级 | 补码原始门级 |
| --- | ---: | ---: | ---: | ---: |
| [原版](../experiments/stage51timing/results.json) | 42.310 / 161 | 39.009 / 184 | 28.573 / 165 | 30.391 / 165 |
| folded | 47.918 / 170 | 48.690 / 157 | 27.908 / 179 | 33.563 / 160 |
| explicit | 44.897 / 170 | **50.279 / 153** | 24.746 / 176 | 30.160 / 158 |

**原始门级四项都违例。** 上表中的普通 Xumi 门网络均未映射出 `SB_CARRY`。参考 [Yosys 的 iCE40 综合流程](https://github.com/YosysHQ/yosys/blob/main/docs/source/getting_started/example_synth.rst)，另做两项加法器结构恢复。用同一编译器生成[通用 16 位回绕加法器](../experiments/stage53logic/Ad.xum)的门级与字级描述。对原始门级顶层执行 `extract -map gates.il -constports -nodefaultswaps`，只接受恰好匹配两处，再用 `techmap -map rtlil.il` 替换这两处。原门级顶层的摘要与恢复前相同，不重新生成字级乘法顶层。分别用 SAT 核对通用加法、用 `equiv_status -assert` 核对替换前后的整图，随后独立综合和仿真。恢复后的默认布局为无符号 44.715、补码 46.940 MHz，仍需调整布局。

选定结果如下。SA 指 `--placer sa --starttemp` 后的温度参数。种子 41 参与结构与布局选择，表中四项正常退出。

| 工程与配置 | 布局 | LUT4 / CARRY | LC | 数据引脚 | MHz | 裕量 ps |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| folded 无符号字级 | SA 200 | 152 / 12 | 170 | 47 | 50.178 | +71 |
| explicit 补码字级 | 默认 | 134 / 12 | 153 | 46 | 50.279 | +111 |
| folded 无符号门级恢复加法 | SA 200 | 150 / 12 | 168 | 47 | 50.113 | +45 |
| explicit 补码门级恢复加法 | SA 100 | 137 / 12 | 156 | 46 | 52.334 | +892 |

## 独立种子与位置复用

[主档](../experiments/stage53logic/results.json)保留 10 份网表的全部 53 份[时序报告](../experiments/stage53logic/reports.json.gz)。另用 71～75 各自配对自由布局与固定布局，[补充档](../experiments/stage53logic/fixed.json)保留 40 份[位置与时序报告](../experiments/stage53logic/fixed.json.gz)。先复现主档种子 41 对应的电路、时序和 ASC。随后只把其全部 `ICESTORM_LC` 位置交给[布局前脚本](../experiments/stage53place/place.py)，逐一核对打包后单元名、位置唯一性和布线后的实际 `NEXTPNR_BEL`。不给 I/O 和互连指定位置。所有固定组位置均一致，每组仍产生五份不同的 ASC。

| 工程与配置 | 自由 1～10 通过 | 自由 71～75 通过 | 固定 71～75 通过 | 固定组裕量 ps |
| --- | ---: | ---: | ---: | ---: |
| folded 无符号字级 | 0/10 | 0/5 | 5/5 | +71 |
| explicit 补码字级 | 0/10 | 0/5 | 5/5 | +111 |
| folded 无符号门级恢复加法 | 0/10 | 0/5 | 5/5 | +45 |
| explicit 补码门级恢复加法 | 7/10 | 4/5 | 5/5 | +640～+892 |

[端点检查](../experiments/stage52pipe/check.py)核对唯一时钟和频率、全部 32 个同步复位、16/16 个输出寄存器及其实际连接的数据输入引脚，关键路径延迟逐段相加。固定位置仅验证同一电路在同一器件与工具下可复用。更换网表、约束或周边逻辑后需要重新布线。未指定 `rst`、`a`、`b`、`result` 的外部预算，没有接口时序、保持或实板结论。

## 数字回放与复测

[逐拍模型](../experiments/stage53logic/__init__.py)先检验连续复位、满速交付和两处在途单拍复位，然后把全部 65,536 对输入连续送入，末尾再送零读出最后一项。共 65,546 拍，首拍检查沿后，随后每拍同时检查沿前和沿后。四份 Xumi 解释执行与十份 Yosys 映射后 Verilog 用 Icarus 12.0 加同版 `ice40/cells_sim.v` 均通过。

补充布局组还重放了四份按摘要去重的打包后 Verilog。按[相同模型控制](../experiments/stage53place/replay.py)，`-g2005` 各通过全部 65,546 拍，`-g2012` 均在首拍期望零时观察到 `xxxx`，保留为失败。仿真不包含物理延迟。

按[既有程序构建方式](stage-52pipe.md#从仓库根复测)准备 `26dc4db` 默认版和工具环境。两个全量入口默认核对归档，可另加 `--out 新目录` 写入新记录。离线测试还会交换两个逻辑单元的位置，确认能检出错位。

```sh
python3 -m unittest discover -s experiments/stage53logic -t .
exe="$work/opt/release/xumi"
python3 -m experiments.stage53logic --compiler "$exe"
python3 -m experiments.stage53logic.fixed --compiler "$exe"
```
