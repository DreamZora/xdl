# PIR 实现前要排除的上游故障

2027-01-01 · [Xumi 基线 f20a46f0](https://github.com/DreamZora/xumi/tree/f20a46f0408088accb9fc223075cf13132ce36b3443fe288b39c0c20c13bc970) · [分层职责](../architecture.md#分层物理实现-ir) · [责任阶段](../roadmap.md#pir-的实施顺序)

**先查同类故障如何发生，再选实现。** 下面区分已报告的错误、文档明确的约束和本仓库已有观察。右列是要验证的判据，不是 PIR 已通过的结果。外部项目已修复，不代表相同错误不会出现在新的实现中。

## 实施时如何使用

1. 每次引入或替换映射规则、求解器、数据源、时序模型、编码器或独立参考时，按实际版本检查相关项目的源码、问题单、修复和回归用例。下表是起点，不限于这些项目。记录触发条件、受影响的 IR 边界和采用或舍弃的原因。
2. 在实现前将适用案例转成最小正例、只改一处的坏例和恢复步骤。登记输入、独立预期、应被哪一层拒绝或改选。若 Xumi 无对应语义，说明为什么这条路径不可达，不为复现上游而扩展语言。
3. 在 Actions 中让故障对照确实触发判据，再用实际候选复跑。保留首次偏差、修订、命令和证据，回写[反馈处理结果](../feedback-results.md)。现有反例若覆盖同一故障，直接复用；公开案例不充当独立保留题。

## 从上游问题到 Xumi 判据

| 阶段与边界 | 已知条件与依据 | 必须能区分的结果 |
| --- | --- | --- |
| 184、192 · 求解器交接 | [Yosys #6151](https://github.com/YosysHQ/yosys/issues/6151) 报告形式后端漏掉性质，[#6164](https://github.com/YosysHQ/yosys/pull/6164) 增加显式拒绝。这里借鉴的是丢失必需条件的机制 | 184 先交给现有求解器，192 再换算法。输入同时含可达约束和禁止占用条件。故意丢掉后一项，即使得到连通方案，检查器也须按**原始问题**拒绝。求解器缺能力应在搜索前说明，不能报告无解 |
| 184、186、193 · 器件索引 | [VPR 9.0.0-dev 的开关编号说明](https://docs.verilogtorouting.org/en/latest/vpr/command_line_usage/)指出时序角变化可能改变开关编号 | 对两条端点相同、配置或极性不同的边重排索引，再换速度角。按稳定身份重绑后复算时序；无法唯一匹配时失效。不能只查首尾导线，也不能把旧下标当新边 |
| 184、191 · 配置义务 | [VPR 的 genfasm 文档](https://docs.verilogtorouting.org/en/latest/utils/fasm/)说明打包和布线不处理 FASM 注解，未用参数映射也可能无告警 | 把一个必需模式字段拼错。即使当前设计恰取默认值，也要定位未消费的声明；两条不共线的路径反写同一位，应在搜索时暴露，不能只等编码失败 |
| 185、187 · 综合与重写 | [Yosys 0.69 #6214](https://github.com/YosysHQ/yosys/issues/6214) 在移位合并中先裁切再扩展导致确定值变成错误常量；[#6238](https://github.com/YosysHQ/yosys/pull/6238) 已合入修复 | 在能表达该操作的综合视图中，取两位有符号输入 `x=01`，逻辑右移两位后再逻辑右移 `1+x[0]` 位，判零后寄存。首沿后应为 1；检查缩窄、符号与未知位。所有档位和不同映射顺序都不能退成 0 或未知 |
| 187、188 · 候选与实际占用 | [FPGA Interchange #76](https://github.com/chipsalliance/python-fpga-interchange/issues/76) 的两路直通要求不兼容的 LUT 方程；[nextpnr #706](https://github.com/YosysHQ/nextpnr/pull/706) 在全局选路时考虑了站内直通 | 让两路共享低半张表，先取兼容方程，再改一行。第二次必须改路、重映射或明确拒绝。交换处理顺序不能双占，撤销一路不能释放另一条仍使用的位 |
| 189 · 时序覆盖 | [OpenROAD #11751](https://github.com/The-OpenROAD-Project/OpenROAD/issues/11751) 中条件弧屏蔽了本应保留的时钟沿，修复随 [#11791](https://github.com/The-OpenROAD-Project/OpenROAD/pull/11791) 合入 | 门控使能恒高，条件弧只覆盖下降沿。默认上升沿仍须到达下游寄存器。单删必需弧时必须报缺项；受检端点减少不算时序变好 |
| 190 · 存储语义 | [Yosys 0.52 说明](https://yosyshq.readthedocs.io/projects/yosys/en/v0.52/getting_started/example_synth.html#memory-blocks)中的 iCE40 硬 RAM 不保证同拍同址读旧；[本仓库的 UP5K 读回](../stage-175.md#回读必须从镜像开始)还发现模型读写沿与配置位可能不符 | 同址读写、接受后翻转输入与复位、停高再恢复。核对接受沿、实际写沿和读出值；不合法候选不能参与评分。反沿实现计入捕获寄存器和半周期预算 |
| 191 · 配置与编码 | [FASM 规则](https://fasm.readthedocs.io/en/latest/specification/line.html)中的特征 0 表示保持默认；[X-Ray c9f02d85](https://github.com/f4pga/prjxray/blob/c9f02d8576042325425824647ab5555b1bc77833/utils/fasm2frames.py#L171-L250)会补写同组未用 I/O；[OpenFPGA 1.3.0 省零条件](https://openfpga.readthedocs.io/en/stable/manual/openfpga_shell/openfpga_commands/fpga_bitstream_commands/)依赖复位保证 | 以初值 1 区分不写和清零。两组各留一个未用脚，仅一组触发补写。缺复位依据不得省零；对[GateMate 全零 RAM](../stage-181.md#从原生镜像恢复行为)删掉整帧，不能仅凭解包文本为空判通过 |
| 192、193 · 局部撤销与恢复 | RapidWright [#1404](https://github.com/Xilinx/RapidWright/pull/1404)处理保留网经过 LUT 的情况，[#1412](https://github.com/Xilinx/RapidWright/pull/1412)撤回该特判并按树路径恢复，另处理固定弧 | 新网必须占用旧网可释放的一段才可布通。强制局部拆网，查全部接收脚、站内连接、共享干线、锁定弧与配置位；故意让重布失败，回滚后旧解必须仍可复验 |
| 194、196 · 数据迁移 | [Project Tang 的 EG4 资料边界](fabric-eg4-yadan.md#目前到哪一步)：型号与帧几何不等于站点、开关和位表齐全 | 保留正确型号和帧长，仅删实际需要的位映射，必须在原生交付前拒绝。换同封装异器件、调换数据修订再恢复；不能凭 TD 输出或预制外围补齐 |
| 195、197 · 性能证据 | [FineMap 更正与 CUFR 的计时范围](fabric-speed.md)分别涉及未优化的基线和关闭时序驱动的局部布线 | 给计时汇总器一份未优化基线、缺时序阶段或只保留最快种子的记录，必须判不可比。检查点生成、失败重试、复查和落盘都按[统一口径](fabric-benchmark.md)计入 |

## 验收边界

搜索结果的独立检查器直接读取原始需求、器件事实和待验方案，不借用求解器的“已合法”标记。器件镜像另从实际字节恢复连接和行为；同一解码程序与自身往返只验证格式。对照工具与资料不一致时，分别保留原输出、修订和首差，查清差异之前不得按较有利的一方签收。

## 冻结候选如何检出这些错误

[Actions 53181873570](https://github.com/DreamZora/xumi/actions/runs/53181873570/job/164687222706) 在 [`43051ffc`](../stage-196-freeze.md) 跑了下表的 Rust 回归和独立读回。[常规 CI](https://github.com/DreamZora/xumi/actions/runs/53182322916)另验普通与 ORC 测试、双 RTL 和双网表。实器件测量以各链接锁定的修订为准。

| 风险 | 实际检出方式和未覆盖范围 |
| --- | --- |
| 遗漏原问题的条件 | [两种求解器](../../tests/fabric_router.rs)的结果故意改坏位置、占用或连接。[具名数据的复查](../../src/fabric/pir.rs)还要求原始绑定，不能把声明剥成一对裸图绕过检查。没有引入 Yosys 的形式后端 |
| 索引和时序误复用 | [快照](../../tests/fabric_incremental.rs)面对重排、删边、损坏和换角会失效或拒绝；[实际换速](../stage-193-series.md)淘汰 −10 ps 的旧解。[备用钟被关断](../../tests/fabric_timing_cache.rs)时不得继续复用旧时序 |
| 漏消费声明、误信选路日志 | [错误字段与实际默认开关](../../tests/fabric_configuration.rs)、[同码冲突与汇合](../stage-184-description.md#同码冲突与实际导通)、[远端反写与共享通道](../stage-188.md)分别在编制、配置复查和搜索中核验。只有能区分实际启用状态的编码才可交付 |
| 裁切、扩展与合并 | [显式切片实验](../../experiments/stage187/logic/README.md)核对四个二态输入、首沿和符号扩展，改判零极性会在 01 出错。当前没有对应的动态移位合并，不能把该实验算作九档四态等价证明 |
| 直通与逻辑互占 | [双输出](../../tests/fabric_fracture.rs)核对共享输入、重叠位写值和两个出口；[双 M 与 L 的重选](../stage-188-eg4.md)逐位翻转配置，封出口后拒绝，再恢复 |
| 时钟沿及存储端口 | [下降条件弧](../../tests/fabric_timing_cache.rs)不能屏蔽默认上升沿；[独立 STA](../stage-189.md)区分半周期违例和缺弧。[反沿写与同址旧值](../../tests/fabric_storage.rs)用接受后改变的输入检验，另核对[实际器件弧缺口](../stage-189-coverage.md) |
| 配置与编码 | [101 字帧](../stage-191.md)检查补写、纠错、填充、校验和不允许省略的零。两套程序另用[原生镜像](../../experiments/through197/kits/README.md)检查错误内容、错掩码和撤回 |
| 撤销时误释放 | [局部重布](../stage-192-routing.md)验证 64 个接收脚共享的硬连干线；[失败后恢复](../../tests/fabric_router.rs)仍以原始约束检查上个可用解，不把本轮的临时占用提交 |
| 目标和模型替换 | [公开资料](../stage-194-targets.md)检出漏真值位、旧时钟表、错封装或速度级。[EG4](../stage-194-eg4-public.md)仅能核对逻辑子图，尚不能执行真实 EG4 位表删行或从原生镜像回放 |
| 计时偷换基线 | [参考汇总](../stage-197.md)拒绝未优化构建、缺时序、只留最快种子等十种坏记录。[厂家推荐组合](../stage-197-quality.md)首轮外部 RAM 解码失败仍在分母，不能拿工具退出成功作验收 |
