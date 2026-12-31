# Arch 如何让代理更早发现硬件错误

本篇静态核对 [arch-com v0.74.2](https://github.com/arch-hdl-lang/arch-com/tree/v0.74.2) 的编译器、测试和[论文 v3](https://arxiv.org/html/2604.05983v3)。没有在本机运行 Arch。对 Xumi 最有用的经验是为每一轮修改保留三份独立证据。类型检查确认规则，独立向量检验生成的 RTL，综合结果用来衡量硬件成本。

## 参数约束应跨过模块边界

Arch 区分常量参数和类型参数。常量可带编译期 `where` 约束。[缓存实例的负例](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/param_where_constraints.rs#L147-L165)让 `l1d` 传入 `SIZE=3`，违反 `Cache` 的二次幂约束。测试同时检查出错实例、实际值、声明模块和原约束。这样代理能确定应修改哪个调用点。另有[独立编译测试](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/param_where_constraints.rs#L274-L357)要求约束经过接口文件传给下游，而通过检查的约束不改变生成的电路。

## 时钟域与复位域要分开检查

Arch 用 `Clock<D>` 标明域，寄存器声明关联复位和值，时序块选择时钟和边沿。[真实回归样例](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/rdc/rdc_n1_rdc_safe_does_not_suppress_cdc_fail.arch)中两个域共用异步复位，B 域直接采样 A 域的 8 位寄存器。早期编译器在用户豁免复位域交叉（RDC）时，也跳过了时钟域交叉（CDC）检查。[v0.72.3 拆开检查条件](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/cdc-rdc-evidence.md#L80-L110)后，该样例重新报错。[v0.74.2 源码](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/src/typecheck.rs#L1923-L2056)仍保留反方向的历史行为，豁免 CDC 也会跳过共用异步复位的一项检查。

[项目的覆盖清单](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/cdc-rdc-evidence.md#L111-L122)还记录了调查时的盲区。派生时钟可沿用父域标签，双时钟 RAM 的端口域正确也无法证明读写一致。复位恢复与移除时间仍须做静态时序分析。Xumi 应在报告中列明未检查项，避免把域类型匹配当作物理时序保证。

## 代理反馈要包含后端结果

[Arch 本地纠错检索](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/README.md#L109-L122)收集同一文件从编译失败到成功的修改。用它寻找相似修复很方便，但删除一条检查也可能使编译成功。建议给反馈附上实际执行的回归、未覆盖项和首个失配周期。

验收还要区分评测任务。[论文 §11](https://arxiv.org/html/2604.05983v3#S11)说明，CVDP 的 302 个任务中，作者选取了 287 个适合从头生成的题目，排除了包括保留原设计、修复现有 RTL 和限制门数在内的 15 题。Xumi 恰好需要覆盖这些修改任务。把生成与修复分开统计，才能判断诊断对第二次尝试的帮助。

[原生仿真](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/README.md#L38-L62)直接生成 C++20 模型，能复用 Verilator 风格测试。[Python 接口](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/doc/arch_sim_cocotb.md#L218-L235)将 X/Z 解析为零。更隐蔽的风险见[同步 FIFO 回归](https://github.com/arch-hdl-lang/arch-com/blob/v0.74.2/tests/fifo_nonpow2_test.rs#L1-L16)。旧 RTL 生成器按二次幂回绕指针，深度 1 永不报满，深度 3 接收第 4 项。原生模型和形式表示均能处理这些深度。修复后使用同一激励对照原生执行与 Verilator，测试明确排除了异步 FIFO。

硬件成本也取决于表达方式。[论文 §10.5 表 10](https://arxiv.org/html/2604.05983v3#S10.SS5)报告 MM2S 线程版集中地址驱动、提取共享数据、改用增量地址后，外部 Yosys 综合从 1431 个通用单元降到 680 个。应保留改动前后的结构数据。这项结果没有验证直接门级输出能力。

## 给 Xumi 的验收建议

1. 沿用[时钟契约](../clocking.md)，在同一设计注入非法复位释放和多位跨域直连。分别处理其中一项，要求另一项仍指向源寄存器和目的时钟。若引入豁免，限定规则与路径。
2. 将[两项 FIFO](../../examples/fifo2/next.xum)扩成参数化队列后，测深度 1、2、3、5。填满后暂停出队，再尝试写入，随后连续出入超过四倍深度。分别核对握手沿前的交付值和沿后的占用数。
3. 给[流水线](../../examples/pipeline/next.xum)注入有效位提前一拍的错误。依次记录静态诊断、原生模型与外部 RTL 的首个失配。另测未初始化载荷，用四态参考揭示二态模型可能掩盖的错误。
