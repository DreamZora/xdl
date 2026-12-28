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
