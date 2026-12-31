# pyCircuit 如何验证参数化电路和多时钟仿真

2026-12-23 静态查阅 [主分支 86085c5](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/README.md) 的源码和测试，未在本机运行。下文的数字是测试预期。[v6.1.0 发布包](https://github.com/PTO-ISA/pyCircuit/releases/tag/v6.1.0) 曾附带 `pycc` 和 `acc`，所查主分支已[停用这些入口](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/AGENTS.md#L162-L184)。对 AI 而言，示例必须标明可用的工具链版本。

## 一条赋值能看到哪一拍

pyCircuit 静态解析 Python 语法，不执行设计函数。模块拥有持久状态，Rule 组织一起提交的更新。按[语言参考](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/reference/language.md#L1604-L1616)，同一事务内，后一次调用可以读到前一次写出的候选值。独立 Rule 都读取旧值，声明顺序不授予写优先权。因此把语句提取为独立 Rule 可能改变电路。Xumi 的 [`next` 语义](../clocking.md)保留旧值读取，若要转发新值，可用显式组合表达式表示。

[宽计数器测试](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_stateful_static_parameters.py#L1577-L1685)隐藏提供方源码和编译后的实现，只凭接口编译调用方，链接前再恢复实现。这也检验了宽度参数能否跨文件保留。初始值同为 2¹²⁹−2，两个有效沿后，129 位实例回绕到零，130 位实例进位到索引为 129 的最高位。另一个间歇使能的 129 位实例只加了一次。测试把每个宽值拆成三段，用独立整数运算核对单线程、双线程 C++ 和 RTL。由此可区分宽位运算能力与[观测槽的位宽限制](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/development/known-limitations.md)。

## 从源文件到电路

[MLIR 编译流程](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/architecture/compiler-pipeline.md#L3-L34)分三步。ACIR 保存单个源文件的类型、接口与副作用，GFIR 解析实例并保留资源关系，HWIR 落实到存储实例和引脚。常规 C++ 与 SystemVerilog 共用 HWIR。另有[从 GFIR 生成行为 C++ 的受限路径](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/development/source-unit-workflow.md#L94-L115)。[RV32I 的 SKY130 网表](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/designs/rv32i_core/results/synthesis/README.md)经过 sv2v 和 Yosys/ABC，不能据此认定编译器直接输出工艺网表。

[增量测试](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_incremental_build.py#L314-L415)用 Ninja 命令记录核对实际重编范围。给叶模块追加一行注释也会重新发布接口与构建记录，触发叶模块和顶层重编、链接一次，兄弟模块文件内容及时间戳应保持不变。Xumi 可将接口语义与源位置分别追踪，验证普通注释变化时能否只刷新相关位置映射。

## 复位和跨域的证据边界

[寄存器测试](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_anchor_state_reset.py#L190-L273)把仿真初始化与电路复位分开。初值为 5，使能有效时，上升沿保持 5，下降沿加到 6。时钟停低期间拉低异步复位，值应立即变成 0。另有[同步复位对照](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_anchor_state_reset.py#L40-L122)，在低电平断言要等到上升沿才生效。托管仿真若遇到未知使能导致整次采样失败，[状态和时钟历史一起回滚](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/architecture/system-execution.md#L67-L90)。这种回滚是仿真器的错误处理策略，不能要求实体电路撤销已经发生的边沿。

[CDC 实现](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/compiler/lib/Dialect/ACIR/HardwareCDCGraph.cpp#L236-L351)用目的域两级寄存器采样单比特电平。异步 FIFO 同步格雷码指针，两端各自确认本域和对侧复位释放后才允许传输。[深度检查](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/compiler/lib/Dialect/ACIR/HardwareCDC.cpp#L77-L90)要求至少为 2 的二次幂。[后端回归](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_anchor_state_reset.py#L1093-L1142)从手写 GFIR 出发，故意把时钟接成普通数据并要求拒绝。该证据不覆盖 Python 前端对任意跨域连接的检查，也无法验证亚稳态。

## 加速必须保留什么

[空闲拍折叠](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/docs/development/clocked-model-execution.md#L8-L47)限于单域、完整状态可见的模型。先执行一拍，确认状态全已知且不变、无事件和握手，并且输入直到下个环境事件都不变，期间也无复位或失败。[累加器回归](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_clocked_fixedpoint.py#L15-L73)要求两种模式均在第 4、13、18、27 拍给出 4、10、18、30。功能模式只计算 8 拍，加入[逐拍递增的计时器](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/tests/system/test_clocked_fixedpoint.py#L338-L380)后必须计算全部 28 拍。耗时还要计入状态比较和调度，不能按拍数推算加速比。

[代理指南](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/AGENTS.md#L60-L79)指定了编写示例的模型和[编写规约](https://github.com/PTO-ISA/pyCircuit/blob/86085c554c501b88af5fc798f5391969668b7a5b/.codex/skills/pycircuit-authoring/SKILL.md#L97-L105)。编译与运行依赖本地工具链，公开流程未要求模型在线参与。Xumi 可沿用按首个失败阶段报告问题的做法，保持验收独立于模型选择。

## 建议加入 Xumi 的验收用例

1. **参数复用**　复用上述宽计数器向量，再改一个实例的位宽。记录重新检查与生成的单元，核对干净构建和增量构建的全宽输出。
2. **跨域**　先让目的钟停转，送入短脉冲和保持电平。恢复后只要求后者可见。若改用带确认的事件通道，对每次已接收请求要求恰好一次交付。
3. **跳拍**　同一激励跑逐拍和加速模式，在长空闲段中插入复位，再打开逐拍计时器。比较完整状态、事件时间和首次分歧，同时记录实际执行拍数与墙钟耗时。
