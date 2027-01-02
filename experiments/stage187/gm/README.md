# CCGM1A1 树形逻辑：公开判例

2027-01-01，起点 `31237d12`。按[第 187 阶段](../../../docs/roadmap.md#让描述覆盖异构资源)
核对一个问题：在相同工作量下，使用实际的两级表树，能否减少从镜像中数出的物理位置？

## 实现前登记

[第 181 阶段](../../../docs/stage-181.md)每个逻辑 CPE 只用一张 LUT2，另一叶闲置，根透传。
[配置定义](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/libgm/src/TileBitDatabase.cpp#L132-L183)
和[原始 CPE_L2T4 模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v#L166-L205)
表明两张 LUT2 可以各送一位到根 LUT2，下半树再经 L20 透传。四个输入不代表任意 16 行方程都能放下。

- **同设计比较。** 固定 [tree_gate](tree_gate.xum)、[10 MHz 时钟](tree_gate.xumt)、[FBGA324 引脚](pins.json)
  和种子 1。同一程序分别读 181 原包和新包，各自生成镜像；新包不读工程、引脚或布线。
  穷举 `dcba` 从 0 至 15，结果为 1 的行是 2、3、5、6、8、9、10、11、12、14。
  [独立测试台](bench.v)核对每个上升沿后与下一沿前的值，首次上升沿前不假设初值。
- **拒绝旧结果。** 基线须有三个逻辑 CPE，新包恰有一个，两个叶表都使用两个输入、根使用两个叶；
  另有不变的一个触发器和一个输出桥。按坐标去重，计入桥接后也必须减少。镜像用 gmunpack 和独立原始
  连接表恢复，以原始单元模型运行，不能依靠布局或生产网表推断行为。
- **错误定位与恢复。** 只将根 XOR 改为 OR，新预期为 `16'hffec`，旧预期在第 7 行沿后首次失败。
  交换 a、b 位置后新引脚表应通过，旧表在第 1 行沿后首次失败。删去一个物理参数行，器件数据加载应拒绝，
  不交付残包。还原后重做生产和回放，镜像须和原新包结果逐字节一致。
- **不可分解的反例。** 四个输入中恰有两个为 1 时输出 1。任意一对输入按其中 1 的数量有三种不同余函数，
  一个叶只能给出一位，不能压入一个双叶树。另在异构叶尺寸和非连续输入分组上核对独立求值。
- **上游风险。** [nextpnr #1615](https://github.com/YosysHQ/nextpnr/issues/1615) 说明反相路径限制，
  [配置器](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/bitstream.cc#L307-L433)
  处理路径极性。这是架构条件。这里沿用原生路由终点同相与逐输入反查；错分组或错极性须在真值回放检出。
  [共用配置冲突](../../../docs/studies/pir-regressions.md)要求不允许另一逻辑或桥接抢占同一树；
  这里保留整颗 CPE 的排他占用，不验证两个半块同时打包。

公开试验走 GitHub Actions。估算的最大时延不代替早晚角，板级行为为 `not_run`。

## 扩展种子与首次偏差

[首次运行](https://github.com/DreamZora/xumi/actions/runs/53170745986/job/164652071869)在
`78e594f1` 制成了 20,480 棵树的器件数据，旧包基线进入展开时在 `a` 报 `E_DOMAIN`。
[具名无复位域](../../../examples/stage62mul/Stage.xum)要求每个数据端口显式归属；
保留时钟、逻辑和延迟，给 `a,b,c,d,q` 补 `@sample`。该次未生成可比较镜像。

保留原种子 1，追加 7、41。每个种子均运行原包、新包、改真值、换脚及撤回，
各自独立解码；每个种子只比较同种子的物理位置和撤回后的镜像。坏包是加载期错误，在种子 1 检查。

## 在 Actions 中复跑

新建的 `…-tree-2` 和 `…-tree-sampled-2` 两份包中，32 个 RAM 站点与对应时序表都显式声明写使能及掩码高有效。此前的 `…-1` 树形包漏了这两项，能读入却不能匹配原掩码 RAM。新工程应重新生成，不能只改包修订。原包仍使用原始 schema 1 和原始配置。计数器完成后按[存储复验](../../stage197/quality/ram.md)运行同一掩码工程。

从仓库根执行，使用 Linux 原生验证环境。按[目标依赖](../../../.github/targets/install.sh)
和[原始制包入口](../../../.github/targets/data.sh)的 `FAMILY=gatemate`、`SCOPE=native`
先做 `prepare`、`generate`、`reference`。使用固定的 Peppercorn `c9fbd13c` 和单元模型
`d803f0b5`；保留 `$DATA_ROOT` 下的原包、`SOURCES`、`PEPPERCORN-LICENSE`。
`$XUMI` 是本次构建，`$OUT` 必须是新目录，`$XUMI_GM_ROOT` 指向已安装的参考工具和模型。

```sh
cargo test --locked --lib fabric::synth::tree
bash experiments/stage187/gm/package.sh "$DATA_ROOT"
python3 -B -m experiments.stage187.gm.check "$XUMI" "$DATA_ROOT" "$OUT"
```

[离线转换器](pack.py)只读原包和受信任的器件库。它按 IM 的物理选择位查找输入线，
核对旧绑定，给 20,480 个逻辑位置各添加一种树形选择。地址、开关文件、互斥资源、
位流帧和旧模式均取自原包。新增 `ccgm1a1-fbga324-tree/` 是独立试用包，不覆盖原件；
原包的校验清单只适用于原包。转换过程不挂载设计目录。

[核验器](check.py)借用[隔离生产](../../stage175/native/run.py)和[独立解码](../../stage181/native/README.md)，
生产时只挂载一个器件包、工程与引脚；宿主解码完成后才用生产网表审计物理配置与所有接收端。
`$OUT/summary.json` 的 `seeds` 按种子对比坐标、表内容、独立回放、首次偏差、恢复与时序覆盖；
`$OUT/<种子>/decode-*/` 下有解包文本、复原电路和回放日志。未提供早晚角和完整 I/O 时序，此处使用原命令，
不以九档选择或时序签核验收。见[器件包与运行入口](../../../docs/stage-187-gm.md)。

## 查看三种子原件

[运行 53171974445](https://github.com/DreamZora/xumi/actions/runs/53171974445/job/164655982760)
的 [GateMate 附件](https://github.com/DreamZora/xumi/actions/runs/53171974445/artifacts/18414059361)
对应[本次程序修订](evidence/53171974445/revision)。[结果与边界](../../../docs/stage-187-gm.md)及
[按种子汇总的原件](evidence/53171974445/summary.json)记录了三次 5 → 3 的位置变化、
六个旧预期的首差和坏包拒绝。复核种子 7 的下半树及故障时：

```sh
archive=experiments/stage187/gm/evidence/53171974445/native.tar.gz
tar -xOf "$archive" stage187/7/decode-tree/replay.v
tar -xOf "$archive" stage187/7/reject-truth/replay.log
tar -xOf "$archive" stage187/7/reject-swap/replay.log
```

[归档](evidence/53171974445/native.tar.gz)按附件原路径保留 15 组镜像、网表、布局与报告，
解码文本、恢复的电路与日志，以及改动后的输入和旧预期的失败记录。第三方工具、模型和器件库
按[软件包版本](evidence/53171974445/packages.tsv)、[原包来源](evidence/53171974445/SOURCES)
及[单元模型修订](evidence/53171974445/model-source)另取。原附件的 `sources` 在此保存为
`model-source`，避免和 `SOURCES` 在不区分大小写的文件系统上重名。

## 第 197 阶段追加预登记：同一计数器上的树与表内寄存

基线 `584511d4`。原 [GateMate 对照](../../../docs/stage-197-quality.md)用
[相同的使能计数器](../../stage181/pulse_count.xum)时，原生配置占 29 个 CPE，
套件为 14、15、15 个。这里检验不改电路、不改程序，只增加描述选择能否缩小差距。
不修改前面的四输入公式、原包或树形包。

- 在同一修订、器件、[7 个引脚](../../stage181/pulse_count.ccf)、10 MHz 和种子 1、7、41 下，
  比较原包、现有整树包，以及整树包再提供两输入表内寄存。每处的第一张 LUT2 可直接送入本半树的 FF，
  LUT 的旁出与单独寄存仍保留为其它模式。各模式独占原来的两个半块，不用虚构的完整 LUT4。
- 每份从实际镜像独立恢复驱动、真值与正沿 FF，核对 [24 拍台架](../../stage181/pulse_count_tb.v)
  中的复位优先、回绕、暂停和恢复。复用[低两位接反和 CRC 故障](../../stage197/quality/__main__.py)：
  按错误表回放应在更新 1 读到 2 而非 1，恢复后通过。另改步长为 3、互换输出脚、撤回；
  新预期要通过，旧预期分别在更新 1 读到 3 和 2。撤回重新生成与原候选相同的镜像。
- **少占位置**按独立解包的块坐标和非零 CPE 槽号去重，不按生产报告加总。
  同一种子若未少于 29 个，不能计作缩小差距；要称为达到该项参考，还须不超过同种子套件。
  另查 4 个非直通寄存选择、各输出桥、所有开关和配置位，确认每次合并都确实出现在镜像。
  不允许以少算桥、少算状态或增加一拍换取较小面积。
- **路径**按实际开关、发射与捕获弧复算已知同域最大延迟，各种子的慢点或覆盖退化单列。
  不得以配置槽减少推断时序改善。IOES、外部窗口、保持和偏斜按缺项记，禁止用小电路通过
  代替同质量厂商判胜。

[原始模型](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v#L166-L205)
对下半树另经 L20，`1100` 才能直接输出本侧结果。上半树须明确选择本侧 DIN2。
[触发器控制](https://github.com/YosysHQ/prjpeppercorn-test-cases/blob/d803f0b5b5578d0452d0db894e43ee31fb01ffa0/cpesim.v#L289-L344)
与[配置极性](https://github.com/YosysHQ/nextpnr/blob/4f840b1d7d5fddc0f15aebb8126e65423e70dfd6/himbaechel/uarch/gatemate/bitstream.cc#L378-L405)
分别复核；[反相通路](https://github.com/YosysHQ/nextpnr/issues/1615)可能改变实际方程，
本项不引入 MX8 或借用专用进位。用 [Peppercorn 原始弧名](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/chip.py#L339-L389)
按每个地址脚求 `_SEQ_INn_FFh_D` 加 `del_Setup_D_L`，缺任一半块不能拿另一侧的值顶替。

在同一 `target_scope=187` 的 GateMate 作业中完成前面的树形包制备和原例回放后，运行：

```sh
bash experiments/stage187/gm/counter.sh "$XUMI" "$DATA_ROOT" "$RUNNER_TEMP/evidence/counter-197"
```

[制包](pack.py)在原有隔离目录之外另建 `ccgm1a1-fbga324-tree-sampled`，
每处释放原先固定为 `1010` 的第一叶，改接四个独立配置位。保留第二叶、根直通、时钟、
使能和两个异步控制的原始设置。每半块只提供两输入寄存表，不能将整个 L2T4 视作四输入寄存表。
上半用 IN1/2 到 FF2，下半用 IN5/6 到 FF1。按 `worst_spd` 末列，两个输入的建立要求是
654、619 ps。时钟至 Q 上界为 `max(232+243,232+231)=475` ps。
[独立检查](sampled_timing.py)直接读锁定原件，见 `counter-197/sampled-timing.json` 的
`records`、`rejected` 与 `verified`。下文保留首次手算与更正依据。

[对照入口](counter.py)生成 `counter-197/summary.json`，每项 `positions` 为配置槽数，
`roles` 区分透传寄存、表内寄存、组合树、简单表与桥。按同一标签查看
`decoded/decoded.txt`、`decoded/replay.v` 和 `decoded/reference.log`，
再看 `occupancy.json` 的配置与路线核对、汇总中的 `timing` 和 `faults.json` 的拒绝与恢复。
若末尾的资源门槛失败，保留各项已完成的结果；未执行的项不作通过处理。

### 首次偏差：表内寄存 I1 的建立时间

[Actions 53185555446](https://github.com/DreamZora/xumi/actions/runs/53185555446/job/164698874260)
在 [`140eb07e`](evidence/53185555446/revision) 的 [counter.py 第 119 行](https://github.com/DreamZora/xumi/blob/140eb07e489f496aec1aab5b721b8dff2d41587441df0810eca7c80fb6d85744/experiments/stage187/gm/counter.py#L119)
[拒绝了 619 ps](evidence/53185555446/failure.log)，首次手算的 614 ps 是错的。
保留该次 [12 份交付和回放](evidence/53185555446/counter.tar.gz)
及[故障记录](evidence/53185555446/faults.json)。三种子都观察到 29 → 17 → 14 个配置槽，
但未执行完表内寄存模式的逐路时序复核，不能把该次计作通过。

**错在读取了下一条记录。** [Peppercorn 1.15 原始库](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/delay/cc_worst_spd_dly.dly)
解压后，[80 字节的 Tdel_rec](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/timing.py#L74-L105)
先存六个小端有符号整数，再存 4 字节选择、1 字节名长，之后才是名称。初次按名称后面读到的数值
是下一条弧的转发列；原来记录的 452/417 属于 IN1/2 → LH1，601/561 属于 IN5/6 → FF2。[48 字节的 Tdel_rec_tri](https://github.com/YosysHQ/prjpeppercorn/blob/c9fbd13c7d671a41285d2cc176842a601611ea3e/gatemate/timing.py#L108-L131)
从名称前 17 字节取三列建立时间，不能从旧包总值倒减。

| 名称 | 记录起始字节 | 上升 min / typ / max (ps) | 下降 min / typ / max (ps) |
| --- | ---: | --- | --- |
| `_SEQ_IN1_FF2_D` | 1915728 | 428 / 486 / 545 | 421 / 487 / 554 |
| `_SEQ_IN2_FF2_D` | 1916528 | 386 / 452 / 519 | 400 / 453 / 507 |
| `_SEQ_IN5_FF1_D` | 1918848 | 328 / 361 / 394 | 326 / 373 / 420 |
| `_SEQ_IN6_FF1_D` | 1919648 | 278 / 329 / 380 | 295 / 326 / 358 |
| `Setup_time_D_L_to_CL` | 12809764 | 100 / 100 / 100 | 同一要求 |

因此 I0 为 `max(554,420)+100=654`，I1 为 `max(519,380)+100=619`。
旧手算用 601 代替 554，又从 654 倒减得到错误的建立项 53，两个错误在 I0 上相消。
在 I1 上，转发高估 42 ps，建立项低估 47 ps，故合计恰少 5 ps。
复验须从独立原件解析所有表项和两路时钟至 Q，显式拒绝原 614 ps 后核对真实包，
复跑三种子、故障与全部路径。不能把正常解码或原生报告用作时间预期。

### 更正后复验

[Actions 53187122904](https://github.com/DreamZora/xumi/actions/runs/53187122904/job/164703833470)
在 [`ae0c7775`](evidence/53187122904/revision) 完成三种子及恢复。
[原列复核](evidence/53187122904/sampled-timing.json)拒绝了错误的 614 ps，
[全部结果](evidence/53187122904/summary.json)保留 12 份原生实现的占用、读回与逐项时序覆盖。
对照和原件读取方法见[计数器实测](../../../docs/stage-197-trees.md)。
