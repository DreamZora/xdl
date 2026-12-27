# 第 15 阶段　工程资源报告

## 验收前登记

[F18 与 F11](language-feedback.md) 沿用[第二轮资源试验](../experiments/round2/resources/README.md)的来源核对和[存储实测](../experiments/stage8b/resources/README.md)的独立判据。补上用户指定的工程、特化、时序与镜像。使用冻结的默认编译器和公开案例。不改核心，不增加默认编译成本，不赋予示例或库名特殊含义。

- 从根目录用 Python 3.10+ 运行 `python3 -m xdl_tools.resources examples/storage/ram.xdl --compiler target/release/xdl -P D=3 --synth all`。去掉 `--synth all` 只测源级。带综合的验收使用 Yosys 0.52。
- 按实例累加，按特化保存来源。8 位 RAM 深度 3 → 5 → 3 要恢复原报告，存储 24 → 40 → 24 位，读旧值寄存器保持 8 位，写掩码仍有效。SV、V、字级综合前各查 1R1W，门级应无数组。四路综合后触发器均增加 16 个。另查同名换 ROM 镜像的失效、编译失败与恢复。
- 用 Mac2 检查两个实例共享 Mac1 和 Mul8 定义，展开共 96 位寄存器。乘法器推断以真实单元计。用 Rig 检查两份时序、多个特化与 25 条路径。用 TileQueue 核对八个独立的 2 × 32 位 1R1W。锁存器、跨域同步与异步复位释放另计。通用综合记录组合级数，不能代替器件面积、时序、布线和功耗。
- 用 `--compare` 对照两份有效结果，`--verify-report` 要求当前工程重跑后完全匹配，`--verify-map` 交叉检查外部网表映射。换参数、换镜像、过期映射、错误路径、错端口、不同顶层、报告受损、缺综合工具与编译错误均应有独立反例。失败不得返回成功报告。区分失效范围推断与编译器实测重建。
- 回归命令为 `XDL_COMPILER=target/release/xdl python3 -m unittest discover -s experiments/resource_checks -t .`。分别记录工具版本、实际执行路径、反例、漏项和未验证结论。
