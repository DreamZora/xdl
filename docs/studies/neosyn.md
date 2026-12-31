# Neosyn C⏚ 的时序、跨域检查与代理反馈

调研于 2026-12-23。静态核对 [cg-compiler 3.6.0](https://github.com/Neosyn-Logic/cg-compiler/tree/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d) 和 [cg-agent-kit eb25d5e](https://github.com/Neosyn-Logic/cg-agent-kit/tree/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726)。在线手册部分页面标为 3.2.0。涉及版本差异时以代码和回归用例为准。本次未运行 Neosyn 工具。

**最值得借鉴的是让代理看到验证边界。** 例如同一个跨时钟域（CDC）设计，快仿能检查数据顺序，却可能完全看不到一次丢数。结果需要同时给出实际执行模型、覆盖的行为及未验证项。

## 参数如何变成硬件

C⏚ 延续 Synflow Cx。[语法](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/plugins/com.neosyn.cg/src/com/neosyn/cg/Cg.xtext#L89-L170)允许叶子任务 `task` 和组合多个实例的 `network` 都接收常量参数。角括号形参归入常量声明，参数可以决定端口宽度和数组深度。[任务手册](https://neosyn.io/docs/language/tasks)说明每组不同实参生成一个特化模块。同一模块定义可以复用，每个硬件实例仍有自己的状态。

任务内同拍语句顺序执行，`fence` 划出周期边界，编译器构造状态机。[仿真手册](https://neosyn.io/docs/bytecode-sim)区分同拍可见的普通端口、下一拍可见的 `push` 和有反压的 `stream`。例如同拍先写数组再读回做判断，C⏚ 预期读到新值，[3.6.0 修复记录](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/CHANGELOG.md#L102-L106)提到这里曾读到旧值。Xumi 的 [next 草案](../clocking.md)按旧状态统一取样。移植此类算法时应显式传递新算出的值，RAM 读写冲突另订规则。

## 时钟绑定和复位会改变结果

[属性手册](https://neosyn.io/docs/properties)给出默认低有效异步复位，允许改同步、极性或取消复位。时钟数相等时可按位置配对，单一父时钟可重复绑定多个子时钟。[T243 回归](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/plugins/com.neosyn.cg.tests/src/com/neosyn/cg/tests/ClockAssociationBlockingTest.java#L34-L84)固定了一个危险反例。三钟父模块实例化双钟子模块时，旧实现静默取前两个时钟。现在缺少映射会阻止构建，诊断列出两组时钟并给出具名绑定示例。

[3.6.0 的目标选项](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/CHANGELOG.md#L61-L68)也影响复位释放。指定厂商时，顶层按域加入异步断言、同步释放电路，通用目标沿用原输出。跨域最大延迟约束在 XDC 中生效，在 SDC 中仅为注释。比较后端时要检查首个有效周期和生效约束，不能只比较文件是否生成。

## 为什么单时钟快仿会漏错

[跨域指南](https://neosyn.io/docs/guides/clock-domain-crossing)记录了 3.5.3 之前的 `SynchronizerMux`。源端用一拍脉冲通知写入，慢目的钟可能两次采样都看不到脉冲。作者报告源周期 10 ns、目的周期 14 ns 时曾丢值。改用翻转位后仍要求两次写入至少相隔 `stages + 2` 个目的周期。无法保证间隔的发送方需要确认握手或异步 FIFO。

[商业快仿说明](https://neosyn.io/docs/bytecode-sim#limitations)描述了 IR 降为 JVM 字节码、编译期拓扑排序的路径。全部任务共享一钟，外部任务只留签名。[生成的 HDL 测试台](https://neosyn.io/docs/guides/cross-check-hdl)默认也给各钟相同周期，必须主动改周期才能暴露上述风险。[主页](https://neosyn.io/)的 10 倍宣传没有列出可复核的同负载、同语义对照。

## 代理拿到的证据

[许可说明](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/NOTICE#L10-L35)区分 MPL-2.0 的前端和 Verilog 生成器、单独授权且不可读的标准库实现，以及商业快仿和 VHDL 后端。[MCP 仿真入口](https://github.com/Neosyn-Logic/cg-agent-kit/blob/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726/neosyn_fpga_mcp/cg_mcp_server.py#L3849-L3877)将后端不可用与设计错误分开，可显式选 Icarus。工具还会[检查编译器指纹](https://github.com/Neosyn-Logic/cg-agent-kit/blob/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726/neosyn_fpga_mcp/cg_mcp_server.py#L787-L821)，提示会话期间的版本变化。[综合判定](https://github.com/Neosyn-Logic/cg-agent-kit/blob/eb25d5e9f9b8e7cb155bd0b6d90ec4274a72b726/neosyn_fpga_mcp/cg_mcp_server.py#L1754-L1768)按锁存器和数据通路单元计数分类，不能证明功能正确。

## 建议加入 Xumi 的验收用例

1. **参数隔离**　实例化两个同宽计数器，分别使能，再只改其中一个位宽。比较干净构建和增量结果，检查状态独立、特化数量与重建范围。
2. **跨域路径**　参考 [T318 回归](https://github.com/Neosyn-Logic/cg-compiler/blob/e23c08974d6db81868d0a3640bdbf2b5bbe6b89d/plugins/com.neosyn.cg.tests/src/com/neosyn/cg/tests/ClockDomainCombinationalTest.java#L79-L143)，让 A 域信号穿过两级组合逻辑进入 B 域。要求报告完整路径，改为同域应通过。多域绑定缺失时拒绝按位置猜测。
3. **异步事件重放**　源端在 10 至 20 ns 拉高脉冲，目的上升沿在 8 和 22 ns，直接采样应漏掉。换成带确认的桥后只交付一次。先释放复位并等两端就绪。单钟后端必须报告不支持，双钟后端记录实际沿和交付次数。
