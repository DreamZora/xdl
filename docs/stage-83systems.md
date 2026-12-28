# 第二候选的构建矩阵、系统与编辑复验

本页按[候选验收单](release-checklist.md#83-第二候选的增量验收)预先固定输入和验收范围。仅计从[两次构建](../experiments/stage83build/recheck.sh)的第一份交付包中解出的程序。动态默认版、显式 ORC 与其余构建配置分别记录。预览版和第一候选在四题编辑中用原程序实跑，其他跨版比较取[第一候选的冻结记录](stage-77.md)。

| 层 | 核对内容与不通过条件 |
| --- | --- |
| matrix | [六种配置](../experiments/stage77matrix/README.md)、每种的严格 Clippy、十项忽略用例逐名补跑、全部别名。默认版和第一份静态程序各跑全仓 Python。用冻结修订核对模块、特性和源文件。复验 65,536 对乘积、关闭全积的拒绝及替代实现。长测、模块或独立构建身份不符即中断 |
| language | [十一组检查](stage-71.md)，静态解释和对应 ORC，绑定两个程序的 F45 回执。复现未知控制、外部恒零与等宽错接的已知错误。逐字段比较原工具、原判据和实际观察 |
| mcu、npu | [九组 MCU](stage-72mcu.md)与[四组 N4b](stage-72npu.md)，实际固件、事务顺序、竞争、缓存交接及错误重试。保留日志和各子报告，重算检查结果。N5 单独保留历史检查，不作新上游集成结论 |
| fpga | [R8](../experiments/stage72fpga/README.md)三组固件和四路硬件，ECP5 整机适配模型、HX1K 外设位流回读、错脚及错误分频。离线再次解析引脚、波形、位流与首差，比较 netmap。无需板卡，不推断电气或跨域可靠性 |
| scale | [三组原生、四组扩容](stage-72scale.md)。保留最大成功及下一点的受控拒绝，99 套轮询要求 8,059 拍完整回放。155 套 R8 只测启动与交接。时间和内存单列，不用于判断版本提速 |
| timing、forward、banked | [SG13G2 两组设计](stage-69.md)及[五种写入映射](stage-70.md)。分别比较已检查端点、例外、仿真、引脚与实际写入。保留预期拒绝、外部工具差异及缺失模型 |
| edits | [四题封存首稿](stage-73.md)依次用预览版与 RC1、预览版与 RC2 两两重放。比较修改前、首稿及能编译的错误，核对编辑器坐标、首差和硬件代价。重放计入回归，不新增独立作答或人工评审次数 |

## 从仓库根复测

按[分层验收](../experiments/stage77/README.md)准备工具环境及完整 Git 历史。先用 [83 构建入口](../experiments/stage83build/recheck.sh)完成双构建、F45 与 F50 反例及短测。下例中的 `build` 是该入口的输出目录，`rev` 是对应的完整 Git 修订，`rc1`、`preview` 指向原版构建目录，均保留 tree、dist、default、jit 及 f45.json。每次使用新的工作目录。

```sh
set -eu
run=experiments/stage83systems/check.sh
work="$PWD/target/systems-new"
python3 -m unittest discover -s experiments/stage83systems -t .
sh "$run" init "$work" "$rev" "$build/one" "$build/two" "$rc1" "$preview"
for job in matrix language mcu npu fpga scale timing forward banked edits; do
    sh "$run" "$job" "$work" > "$work/$job.log" 2>&1
done
sh "$run" archive "$work"
python3 -m experiments.stage83systems audit "$work/evidence"
```

[运行器](../experiments/stage83systems/check.sh)在工作目录保留四个指向原构建的符号链接。每层重读交付物并核对程序，所有系统均使用固定修订的独立克隆。矩阵另开两个干净副本，允许设置 `XDL_MATRIX_JOBS=3` 和 `RUST_TEST_THREADS=4`。另设 `XDL_SYSTEMS_PARALLEL=1` 可[同时启动](../experiments/stage83systems/matrix.sh)矩阵和静态程序的全仓 Python 回归，并在空缓存提前编译别名。预编译不计入测试，仍需由原入口逐项执行。各层可独立并行运行，避免和版本性能对照同时执行。遇时限失败时保留首次记录，换空输出目录按原时限复测。汇总前需逐项确认退出值及工具错误。

离线检查仍需包含候选修订的完整 Git 历史，用于核对源码清单和 Cargo 特性。它重读联合摘要、系统原始记录、各项判据和两次配对编辑结果，不运行硬件工具。库迁移、工程补验、交付性能以及对外发布决定分别判定。

## 4332b874 实测

[联合记录](../experiments/stage83systems/rc2/joint.json) `a2c0791a` 汇合 17 项证据。十层全部在指定修订的干净副本完成。交付静态程序 SHA-256 为 `d3f70c13a2e76ab85630cdb56ab18d46b273fb8967235b4464258d97619c4168`。系统、语言和交付 Python 使用第一份静态程序，第二份单独跑安装短测。三程序及内包摘要与独立矩阵一致。双构建的 R7 短测最初因验收器沿用旧程序的报告摘要而被拒绝，复验使用[当前程序身份和原行为判据](../experiments/stage83build/README.md)。

- [六配置](../experiments/stage83systems/rc2/matrix/results.json)使用上述并行选项。默认、关闭默认、RAM 前递、RTLIL 前递、联合配置及 ORC 常规通过数分别为 488、448、488、488、507、507，合计 2,926 次。长测 60 次、兼容别名 53 次、严格 Clippy 六份均通过。动态默认与解包静态程序各自完成 697 个 Python 模块、2,844 项测试，未跳过。不同配置会重复执行相同的测试。
- [十一组语言](../experiments/stage83systems/rc2/language/results.json)与原判据一致，保留外部工具的未知使能差异和恒零反例。预览版分别与 [RC1](../experiments/stage83systems/rc2/prior/results.json)、[RC2](../experiments/stage83systems/rc2/edits/results.json) 重放四题，13 个配置的 12,630 个首稿样本一致，四项故障仍能检出。
- [MCU](../experiments/stage83systems/rc2/mcu/results.json)九组和[计算阵列](../experiments/stage83systems/rc2/npu/results.json)四组均通过。N4b 的 SV 共 37,329 拍，恢复 20,735 拍，N5 只重核 14 项归档测试。[容量](../experiments/stage83systems/rc2/scale.json)七组与 RC1 同判，99 套 N4b 轮询在 180 秒预算内完成 8,059 拍，实耗 92.070 秒，100 套按预期拒绝。该次并行测量不作为提速证据。
- [R8](../experiments/stage83systems/rc2/fpga/results.json)三组固件和四种硬件输出综合前后均通过，netmap 与 RC1 一致。ECP5 整机适配回放 43,538 组，系统钟 25 MHz 和外设钟 12.5 MHz 的同域最差裕量为 7,409 ps、74,721 ps。原模型缺少 DCCA 和 TRELLIS_RAMW。HX1K 外设回读 5,522 组，错脚首差为第 17 步 S 相 94 脚，分频首差为第 252 步 I 相 91 脚。原始冷启动 88 脚第 0 步为 x，重导出第 7 步为 z。两种差异均保留，未扩大保持、跨域和 I/O 时序承诺。
- SG13G2 [恢复工程](../experiments/stage83systems/rc2/timing/stage69/results.json)与[多文件工程](../experiments/stage83systems/rc2/timing/stage69multi/results.json)共 30 份角视图、5,676 项动态观测及 60 项审阅豁免。两次旧包拒绝、14 项故障和两次混锁拒绝均按预期。[写入前递](../experiments/stage83systems/rc2/forward/results.json)正常轨迹差异为零，重复写和相同值错写均能检出。[分组存储](../experiments/stage83systems/rc2/banked/results.json)两个正常设计分别核对 741、8,594 次写入。

执行 `python3 -m experiments.stage83systems audit experiments/stage83systems/rc2` 复核冻结记录。执行 `python3 -m unittest discover -s experiments/stage83systems -t .` 检查档案摘要、漏跑长测、事务响应提前、重复安装、首差丢失及器件缺项。
