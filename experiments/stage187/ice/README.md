# HX8K-CT256：表内寄存与硬件进位的公开判例

2027-01-01，基线 `31237d12`，沿用[原生生产与独立读回边界](../../stage175/native/plan.md)。
本组在[第 187 阶段](../../../docs/roadmap.md#让描述覆盖异构资源)验证两个问题：
寄存器是否能与前级真值表共用位置，同时保留沿前、沿后区别？用硬件进位后，从哪里把结果送到引脚？

## 先约定硬件和拒绝条件

- 固定 `clk=J3`，`x[0..3]=A5 A7 A10 A15`，`q[0..3]=C9 C11 C13 C16`，`overflow=D2`。
  加数为 `{x2,x0}` 与 `{x3,x1}`，组合输出为和的第 2 位（最低位编号为 0）。
  四路正沿采样函数（低位在先）：`x0 ^ x1`、`x2 ^ x3`、`x0 | x3`、`x1 | x2`。
  穷举 16 行，正沿后核对本行，高电平时改变数据再验，下降沿后保持，组合输出随输入更新。
  不借助上电值。时钟目标 25 MHz，缺弧单列，不作时序签核。
- 用同一电路、引脚、约束和种子 1、7、41，分别运行原 `icestorm-20250207-xumi-2` 包和独立新包。
  旧包四个寄存位置只作直通；新包要在同一位置观察到四对非直通函数与正沿 FF。
  必须读出同一块中连续两级硬件进位，低位置进位为 0，第三级用 I3 导出。
  计入完整三处占用，按真实 `(x,y,z)` 去重；每个种子新包的逻辑位置必须少于旧包。
  电路网表、布局和资源摘要只作交付交叉核对，不能为解码或期望补数据。
- 在新副本中单改一个寄存输入函数，旧台架必须报出首差；改一个进位初始值也应改变组合输出。
  换错封装时原生入口应拒绝且没有半份交付。恢复后同种子镜像应逐字节相同，并重新完整回放。
- 映射层另测同一逻辑值既接寄存器又直接旁出。没有旁出脚的组合模式不得吞掉该组合观察点；
  去掉旁出后应可合并。较小表不能承载过宽函数；保留合法分离候选。
  静态数据与实验程序一同提交，运行记录来自 GitHub Actions。板卡、上电和电气行为记为 `not_run`。

## 上游风险与适用范围

[nextpnr #365](https://github.com/YosysHQ/nextpnr/issues/365) 是直接实例化内部单元时的报告，
[#660](https://github.com/YosysHQ/nextpnr/issues/660) 讨论额外进位出口单元的资源成本，
不是本轮工具故障。Xumi 不实例化该内部原语。按 [IceStorm 逻辑块](https://prjicestorm.readthedocs.io/en/latest/logic_tile.html#logic-block)
及 [nextpnr 0.9 编码](https://github.com/YosysHQ/nextpnr/blob/9715a1d56580d0652b4a90d58eb4096ba537e3ce/ice40/bitstream.cc)
核对共享时钟、寄存使能、进位使能和专线。进位只取相应位置的 I1、I2 和前级进位，
不能把专用输出直接当普通互连。IceStorm 20250207 的
[开关数据](https://github.com/YosysHQ/icestorm/blob/7fbf8c0/icebox/iceboxdb.py#L1983)
和[解码器](https://github.com/YosysHQ/icestorm/blob/7fbf8c0/icebox/icebox_vlog.py#L755-L823)
分别给出出口配置与进位表达式；检验其实际解码结果，不根据综合单元名推断硬件。
[共享方程风险](../../../docs/studies/pir-regressions.md)在本例的对应约束是寄存旁出和出口 LC 互斥。

## 在 Actions 复跑

从仓库根运行。先按[目标验证](../../../.github/targets/README.md)的 iCE40 原生环境
准备旧数据根、同一修订的 Xumi 和宿主工具。需要 Ubuntu 26.04 x86-64、
bubblewrap、IceStorm 20250207、Icarus 12 和 Yosys 0.52，三个变量为绝对路径，`OUT` 不存在。

```sh
cargo test --locked --test fabric_registered --test fabric_heterogeneous
bash experiments/stage187/ice/check.sh "$XUMI" "$DATA_ROOT" "$OUT"
```

[check.sh](check.sh) 只在一次性目录中展开 [制包脚本](pack.py)与共用的 IceStorm 表读取器。
隔离制包不挂载电路。新的 `$OUT/data/hx8k-ct256` 与老目录分开；
分享时连同上级的 `NOTICE.ice40`、`SOURCES` 一起提供。生产时只挂载
[设计](flags.xum)、[引脚](pins.json)、[时钟](board.xumt)、两份数据、单个 `xumi` 与运行库。
示例命令见[技能参考](../../../.agents/skills/xumi/references/logic-ice.md)。

[解码器](decode.py)只用实际镜像、公开器件资料、引脚与[独立台架](flags_tb.v)。
每份镜像观察 48 次，每次同时核对四位寄存输出和组合进位。
[交付检查](check.py)随后对照资源、站点、寄存输入时序弧和帧 CRC。
查看 `$OUT/summary.json` 的 `seeds`、`faults` 与 `failures`，各轮实物在
`$OUT/<seed>/{separate,packed}/{native,reference}`。在测试副本把最低输出的异或改为或，
第 3 行正沿应得到 `1101` 而非 `1100`。把解包副本的初始进位改为 1，
第 0 行高电平改输入为 5 时应得到进位 1 而非 0。行号从 0 起。

[三种子读回与故障记录](evidence/53170745986/summary.json)及[结果分析](../../../docs/stage-187-ice.md#hx8k-实测三个种子均由-9-处降到-7-处)
对应 `validation=targets`、`target_scope=187` 的 iCE40 作业。仓库内附[工具版本](evidence/53170745986/packages.tsv)、
六份生产报告和种子 41 的两份解码电路。完整运行附件为 `boardless-ice40-1`。
