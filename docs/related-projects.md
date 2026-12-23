# 和 XDL 目标相近的硬件语言与工具

调研于 2026-12-23。重点看独立语言、AI 能否快速纠错、参数化硬件、RTL 或门级输出和可验证的快速仿真。下文依据项目源码、手册、问题记录和作者论文。没有在相同机器上实测外部项目，不把各自报告的倍率拼成排行榜。“未确认”仅表示列出的证据没有覆盖该能力。

**最接近设计动机的是 Arch，最值得作为工具链对照的是 Veryl。** 前者直接面向 AI 生成的微架构，后者已有从类型检查、RTL 到内置仿真和门级探索的公开使用路径。XDL 可以用“在保持逐拍语义和硬件代价的前提下，完成一次正确修改需要多久”作为验证方向。

## 面向 AI 生成硬件

### Arch

[项目仓库](https://github.com/arch-hdl-lang/arch-com)和[论文 v3](https://arxiv.org/html/2604.05983v3)描述了独立的寄存器传输语言，包含流水线、FIFO、FSM 和仲裁。它把驱动归属、时钟域及有效标记与数据写入的关系交给编译器检查。[CLI 源码](https://github.com/arch-hdl-lang/arch-com/blob/main/src/main.rs)包含检查、导出 SystemVerilog、C++ 模型仿真和有界形式检查。论文中的综合结果使用了外部 Yosys。

- **借鉴**　从最常出错的硬件关系入手。给 [pipeline](../examples/pipeline/next.xdl) 的 `valid` 与相应数据级建立明确关联。若有效标记提前一拍，诊断同时指出两条更新。先用库契约或检查器原型测试效果，再考虑新增语言构造。
- **避坑**　有效性检查无法单独证明反压期间的载荷稳定。[仿真说明](https://github.com/arch-hdl-lang/arch-com/blob/main/doc/arch_sim_cocotb.md)的原生模型有二态限制。论文 §10.5 表 10 中，同一个 S2MM 功能的线程版与 FSM 版分别用了 4051 和 1002 个通用单元，作者将开销追溯到多份并行状态及仲裁。该数据只对应论文的两份设计，提示 XDL 在增加抽象时同步看寄存器数量与逻辑复制。
- **评测边界**　论文 §11 说明了题目选择、工具链调整与评测过程。固定语言版本、隐藏验收用例和模型预算以后，才能用通过率回答 AI 初次生成和修复问题。

### Neosyn C⏚

[语言手册](https://neosyn.io/docs/language/tasks)用任务及周期边界表达时序，常量参数控制宽度与深度，不同实参生成特化模块。[公开编译器](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/README.md)可导出 Verilog，标准库另有许可且源码不可读。其[代理工具实现](https://github.com/Neosyn-Logic/cg-agent-kit/blob/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726/neosyn_fpga_mcp/cg_mcp_server.py#L3820-L4077)给代理提供工具能力探测、已验证示例与编译仿真入口。

- **借鉴**　让编辑器、代理和 CI 复用同一条命令，把支持的语义、实际后端、是否回退、首个错误位置和复现参数一起返回。优先向代理展示能在当前版本编译的反例与修复例。
- **避坑**　[3.6.0 变更记录](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/CHANGELOG.md#L17-L47)提到断言失败曾可能返回成功退出码。[字节码仿真说明](https://neosyn.io/docs/bytecode-sim)也列出时钟和外部任务的限制。XDL 回归同时检查退出码、PASS 标志和超时。[厂商主页](https://neosyn.io/)宣传的仿真倍率缺少本次可比条件，不作为选型分数。

### HDLAgent 与 LiveHD

[HDLAgent](https://github.com/masc-ucsc/hdlagent)让模型借助 EDA 工具反馈迭代 Verilog、Chisel、PyRTL 和 DSLX。它提供了评估新语言的方法。将“从自然语言写计数器”“根据错误修复非法窄化”“修复 FIFO 丢数”分成三类任务，分别统计首次通过、一次修复后累计通过和失败耗时。不要把静态检查通过算成功能通过。

[LiveHD / Pyrope](https://github.com/masc-ucsc/livehd)采用语言无关的语法表示与硬件图，语言服务器面向编辑器和代理报告语法、名称、类型与位宽问题。它把交互时延当作独立目标。XDL 可以先测改一处端口和改一处内部表达式的失效范围。在简单的模块级复用足够快时，暂缓更细粒度的缓存。项目列出的延迟目标不等于本仓库已达到的性能。
