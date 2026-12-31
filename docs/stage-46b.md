# 第 46b 阶段　编解码、计数与数据选择

[试用库 `std.coding`](../experiments/stdlib/std/coding.xum) 提供八个普通 Xumi 组合模块。每项无时钟、复位、存储、握手和副作用，额外周期为零，输入变化后需等待组合路径稳定。试验采用显式逻辑键，调用方可以自行绑定工程库。见[三路选择和复测命令](../experiments/stage46b/README.md)。

## 接口

参数均为正整数，位编号从最低位 0 开始。除单独列出的 `bit` 标记外，引脚均为无符号向量，宽度一时也使用 `uint[1]`。下标宽度为 `bits(N - 1)`，最少一位。表中给出已知输入的行为。

| 组件与参数 | 输入 | 输出及边界 |
| --- | --- | --- |
| [XBinaryToGray](../experiments/stdlib/std/XBinaryToGray.xum) W 默认 8 | W 位 binary | W 位 gray，反射格雷码。无库内上限，实际测试至 65 位。编码器本身不能完成跨域同步 |
| [XGrayToBinary](../experiments/stdlib/std/XGrayToBinary.xum) W 默认 8，至 64 | W 位 gray | W 位 binary，自最高位向低位做前缀异或。任一格雷字均可转换 |
| [XOneHotDecode](../experiments/stdlib/std/XOneHotDecode.xum) N 默认 8，至 64 | index | N 位 one_hot 仅下标处为 1。越界时全零。bit 型 valid 指示下标合法 |
| [XOneHotEncode](../experiments/stdlib/std/XOneHotEncode.xum) N 默认 8，至 64 | N 位 one_hot | 仅恰好一位置位时 valid 为 1，index 为它的下标。空字或多选时 valid 和 index 为零，多选时 multiple 为 1。两标记均为 bit。需要优先选择时另用 [XFirstOne](../experiments/stdlib/std/XFirstOne.xum) |
| [XMux](../experiments/stdlib/std/XMux.xum) N 默认 4，至 16，W 默认 8 | N×W 位 words、index | W 位 data_out 选取下标对应字，最低 W 位为零号字。越界时输出零且 valid 为 0，合法时 valid 为 1。valid 为 bit |
| [XPopCount](../experiments/stdlib/std/XPopCount.xum) W 默认 8，至 64 | W 位 data_in | count 为置位总数，宽 `bits(W)`，全一时精确保留 W |
| [XZeroCount](../experiments/stdlib/std/XZeroCount.xum) W 默认 8，至 64 | W 位 data_in | leading、trailing 分别为最高端和最低端连续零数，各宽 `bits(W)`。全零时均为 W |
| [XReduce](../experiments/stdlib/std/XReduce.xum) W 默认 8，至 64 | W 位 data_in | any_set、all_set、parity 均为 bit，分别表示至少一位为 1、全部为 1、置位数为奇数。附加 parity 位产生偶校验 |

## 工程替换

保留两个原工程。[RV32 字节通路](../examples/rv32/Lane32.xum)的[库版](../experiments/stage46b/Lane32.xum)按字节和半字分别选出数据，并将单字节使能改为独热译码。对齐、符号扩展、错误访问和存储数据移位仍由工程处理。[CORDIC](../examples/dsp/Cordic.xum)的[库版](../experiments/stage46b/Cordic.xum)用独热译码选择象限，以两级四路选择读取 16 个角度常量。保留 16 次旋转、增益补偿、忙时等待和复位中止。

用 Yosys 0.52 执行 `synth -flatten -noabc`。以下列出触发器位数、组合单元数、最长组合门级数。SV、Verilog-2001 和字级 RTLIL 各自实测结果一致，合列展示。组合门级只计单元数，不表示实际时钟周期、面积或功耗。

| 工程 | SV、V、字级各自 | 直接门级 |
| --- | ---: | ---: |
| Lane32 原版 | 0 / 316 / 9 | 0 / 316 / 9 |
| Lane32 库版 | 0 / 311 / 9 | 0 / 311 / 9 |
| Cordic 原版 | 74 / 1161 / 30 | 74 / 903 / 34 |
| Cordic 库版 | 74 / 1142 / 26 | 74 / 881 / 31 |

[字节判据](../experiments/rv32/parts/oracle.py)按小端字节串取数，覆盖 320 组。另用 [CORDIC 判据](../experiments/baselines/cordic.py)独立计算角度常量、旋转每步的内部状态与最终值，共 5,245 拍。该对照验证了选择与译码在两个实际调用者里的适用性。其余六个模块有独立输入和组合试验，尚未通过跨领域迁移、独立保留工程和修改验证，接口未冻结。

## 每个组件自身的代价

[单独综合](../experiments/stage46b/cost.py)从实际输出的层次图中选该特化作顶层，保留该组件的全部输出。下列每格为组合单元数 / 最长组合门级数，所有行均为零状态。前七行以 8 位、64 位为两档，最后一行以 4 路 8 位、16 路 65 位为两档。详见[逐格式结果](../experiments/stage46b/cost.json)。

| 组件 | 小档双 RTL 和字级 | 小档门级 | 大档双 RTL 和字级 | 大档门级 |
| --- | ---: | ---: | ---: | ---: |
| XBinaryToGray | 7 / 1 | 7 / 1 | 63 / 1 | 63 / 1 |
| XGrayToBinary | 17 / 3 | 17 / 3 | 321 / 6 | 321 / 6 |
| XOneHotDecode | 13 / 3 | 13 / 3 | 125 / 6 | 125 / 6 |
| XOneHotEncode | 25 / 7 | 25 / 7 | 196 / 11 | 196 / 11 |
| XPopCount | 26 / 11 | 42 / 11 | 311 / 26 | 297 / 16 |
| XZeroCount | 72 / 19 | 72 / 19 | 254 / 22 | 254 / 22 |
| XReduce | 30 / 5 | 30 / 5 | 254 / 8 | 254 / 8 |
| XMux | 27 / 3 | 30 / 4 | 980 / 4 | 987 / 5 |

**独热编码的取舍。** [初版](../experiments/stage46b/ref/XOneHotEncode.xum)用首尾零数之和判断是否单选。单独综合 64 位时，双 RTL 和字级需要 313 个单元、35 级，门级为 292 个单元、34 级。新实现按每个索引位把输入分为两组。只要有两处不同的置位下标，一定有某一位使两组都非空。将这个冲突条件与下标分别归约，四种输出均降至 196 个单元、11 级。附加验证覆盖宽度 2 到 64 的所有 43,680 对不同下标。

**组合使用有退化。** [Word](../experiments/stage46b/Word.xum) 同时输出首尾零数，[原写法](../experiments/stage46b/prior.json)可与独热编码器共享计数。换用分组判断后，64 位双 RTL 和字级从 1,260 个单元、35 级变为 1,334 个单元、26 级，门级从 1,163 个单元、34 级变为 1,258 个单元、22 级。选用单独使用时代价较低的公开实现。需要相同计数且资源紧张时，可对照现成计数再组合的方案，求和须用保留进位的 `+&`。

## 展开与执行边界

首版 `8a5ebe7` 的选择器把输入前补 16 个零字。实际 4×8 选择会产生 160 位中间拼接，Lane32 的两路半字选择甚至产生 256 位中间值。CORDIC 的整张角度表也有 384 位。这里的 ORC 构建要求每项不超过 128 位，三者均报 `E_TARGET`。

`ca3ddf5` 用静态切片把每次拼接限制在 N+1 个字内，按索引的 8、4、2、1 四个位权选择是否移动。CORDIC 先选每行的列，再从四行中选一行，每次最多拼接 120 位。上述三组恢复 ORC。16 路、每路 65 位时输入本身有 1,040 位，仍显式拒绝 ORC。超限不回退，不计通过。

当前库保留看得见的有限级数。选择器中 15 次单字接线、置位计数的 8 个子树和格雷逆变换的六级前缀异或，都产生了手写重复。建议按[静态展开试验](../experiments/stage47a/README.md)分别验证可检查的展开边界、源位置和特化代价。定宽移位另需明确移出范围后的填充值，并与现有拼接切片和普通库对比。这里未引入新语法。若增加另一种写法，仍要测量展开后的最大中间位宽，防止小接口因内部填充失去原有执行路径。

## 验证与未覆盖项

- [登记](../experiments/stage46b/README.md)在 `2298f53`。默认 XDL 0.6.0 摘要前缀 `d7c506d0`，第 40 阶段 ORC 组合程序 `c523ca09`。后者仅验证二态仿真。硬件使用默认程序导出的 SV、Verilog-2001、字级 RTLIL 和直接门级，分别由 Icarus 12.0 回放综合前后引脚。原始 RTLIL 先由 Yosys 转写 Verilog。逐例检查声明、绑定、实例、源码区间、导出摘要和组合环。
- [主记录](../experiments/stage46b/results.json)的 18 组正常库调用共 11,057 组输入或周期。原工程另有两组 5,565 个样本。解释器全部通过。ORC 通过 17 组库调用和两组原工程，单列宽端口拒绝。四种硬件输出各含 20 组正常和 4 组故障，综合前后共 192 次回放，重复轨迹不增加独立样本量。
- 附加[解释器扫描](../experiments/stage46b/sweep.py)总计 69,492 项，含与主矩阵相同的输入，逐一覆盖 1 到 64 位字、1 到 16 路三位选择、全部双选冲突。对 16 路 65 位的例子，主矩阵用全零、全一、逐字高位和不同下标标记、固定随机数据共 4 组载荷，每组扫完全部下标。解释器另扫 66 组载荷的 1,056 项。[首轮](../experiments/stage46b/prior.json)也对这 1,056 项完成了四种输出综合前后回放。选择器的四份输出和资源结果与本轮相同。宽总线的映射仿真耗时较长，未据此推断工具链吞吐。
- [四个可编译故障](../experiments/stage46b/runner.py)分别反转奇校验、忽略非法下标、错接字节使能、错用象限符号。两引擎及四路综合前后分别在第 1、4、1、19 个样本首次检出。另有 12 项拒绝，含缺失绑定、两次私有成员误用、零值、七项越界与改库后重用旧映射。恢复源码后映射逐字节恢复。
- [四态探针](../experiments/stage46b/unknown.sv)仅检查四种综合前输出。八位字的高位或低位为 X 时，核对部分格雷转换、任有、全有与校验结果。三路选择器中未选数据含 X 时，选中已知字仍须正确，非法下标仍返回零。未覆盖任意 X/Z 组合、未知下标、全部加法与比较传播或综合后未知位。附加校验位只能检测奇数个位翻转，不能证明载荷完整性。

第 43 阶段的默认与 ORC 程序（摘要前缀 `bee3e368`、`3b82c9bf`）另跑 `--quick`。源码与导出摘要、网表映射摘要、所有软件回放、拒绝和故障首差逐项相同。该次未重跑硬件。
