# 第 182 阶段：跨编辑复用仿真指令

在同一个 `xumi --session-v1` 里依次发送下列请求。从仓库根执行，两个累加器各自持有寄存器，但共用一个 `arm` 特化。第二次只换 ROM 镜像，第三次回到原设计。

```sh
cd experiments/stage182
xumi --session-v1 <<'JSONL'
{"version":1,"top":"pair.xum","libs":["arm.xum","lookup.xum"],"images":{"DATA":"data.hex"},"sim":"rows.jsonl","incremental":true}
{"version":1,"top":"pair.xum","libs":["arm.xum","lookup.xum"],"images":{"DATA":"other.hex"},"sim":"other.jsonl","incremental":true}
{"version":1,"top":"pair.xum","libs":["arm.xum","lookup.xum"],"images":{"DATA":"data.hex"},"sim":"rows.jsonl","incremental":true}
JSONL
```

判据：末拍沿后 `a=2,b=5`；`val` 依次为 160、5、160。每次都应核对四拍。中间一稿的 `edit.changes.images` 是 `["DATA"]`，`edit.fragments` 应报告：

```json
{"compiled":["lookup","pair"],"reused":["arm"],"instances":{"arm":2,"lookup":1,"pair":1},"linked":true,"reason":"image","jit":"not_requested"}
```

## 哪一层被复用了

- 顶层 `rebuilt`、`reused` 是工程检查，不证明仿真编译发生过。`incremental:true` 只用于有 `sim` 或 `events` 的请求，自动启用[一次成功撤回](stage-147-edit.md)。原请求不变，不额外输出 `fragments`。
- `edit.fragments.compiled` 在实际构造特化指令时计一次。自底向上，源码、参数、布局、镜像或依赖变化使对应特化及其调用方重新编译。`instances` 另列根和实际实例数。`linked=true` 表示这次重建了整图槽位；此时 `reused` 只列实际取用的旧片段。列表按集合读取。
- `linked=false` 表示直接命中本时钟模式的整图指令；`reused` 此时列出整图覆盖的特化，不再访问局部缓存。`edit.plan=undo` 是成功撤回，不计作新编辑的局部命中。`reason` 给出主要原因，多个变化查 `edit.changes`。换输入不复用输出；失败请求不能挤掉可用的撤回点。
- 默认解释器。显式选 `engine:"orc"` 时，机器码仍按整图和时钟模式生成，`jit=compiled` 或 `reused`。切换引擎时可能已有解释指令但还没有机器码，`plan_reused` 指实际选用的引擎。

## 状态和链接边界

Rust 调用 `Build::incremental_simulation_plan(explicit_clocks)`，再从返回的计划创建对应的解释器或 ORC。不可变的已检查定义持有局部指令、常量索引和重复读别名。实例展开按本次连接重定位操作数；若有前向引用，按依赖次序重排目的和源节点。最后链接本次读口、旧值快照、寄存器、输入和执行槽位。不能把上次的槽号、已写 RAM、未知位或边沿历史传给另一个实例。整图不是按修改大小常数时间更新，仍有展开、布线、链接、执行和回包成本。

## 复测

[预登记](../experiments/stage182/README.md)锁定了输入、故障、恢复和计数。[接口回归](../tests/incremental_sim.rs)对照干净进程，交错运行新旧计划，检查同刻碰撞的拒绝、重试与部分已知位。普通版与静态 ORC 分别运行：

```sh
cargo test --locked --test incremental_sim --test session_v1 --test sim_expansion --test storage_ports
cargo test --locked --features llvm-orc --test incremental_sim --test session_v1 --test sim_expansion --test storage_ports
```

[大工程逐拍复验](../experiments/stage182/systems.md)核对千实例、三钟遥测和 N5 实际写入，并用同一程序联验 173、174 的清单摘要与四种硬件输出，以及 178 的双钟反馈日历。[计时](../experiments/stage182/perf.md)另测新进程、常驻首次、连续新稿、内核与完整回包。不能从减少编译次数直接推算提速或回本次数。

## 两种引擎的实测结果

[系统验收 53143115477](https://github.com/DreamZora/xumi/actions/runs/53143115477) 使用 [`6bae1e72` 的两个解包程序](../experiments/stage182/evidence/53143115477-1/revision.txt)，在无原仓库、无 Python、断网环境中分别运行[解释器](../experiments/stage182/evidence/53143115477-1/182-default.json)和[静态 ORC](../experiments/stage182/evidence/53143115477-1/182-static.json)。完整轨迹和首差均与新进程一致，两种引擎都通过独立预期。下表计的是新稿的特化片段，不把撤回计为局部复用。

| 实际修改 | 本次编译 / 复用 | 独立核对和注入故障 |
| --- | ---: | --- |
| 右路步长从 1 改为 3 | 2 / 1 | 只重编右路和顶层。工程摘要检查 7 拍 28 个沿后值，双 RTL、两级 RTLIL 和两个映射均与新进程一致。用旧预期时第 2 拍 `b` 应为 255，实为 1。 |
| 改 1,024 个寄存器共用的使能写法 | 2 / 0 | 共享叶和根各编一次，16,384 拍正确。仅换激励时整图复用。交换相邻输入后第 33 拍 `delayed` 从 1 变为 2。 |
| 三钟遥测增加转义值 | 3 / 3 | 128 个桶、两个采集端和两条跨域队列不重编。24,576 个事件中交付量从 3,344 变为 3,334，两稿各取消 32 笔。漏掉就绪判断后第 29 个事件 `last_tx` 提前拉高。 |
| N5 外积阵列改乘积算法 | 5 / 3 | 56 个乘法实例共用新片段；延迟、结果存储和 8 个存储银行的片段复用。省掉末次握手判断会在第 66,027 拍提前完成。 |

N5 实际执行 66,309 拍。末字等待 7 拍，第 66,034 拍完成最后一次写入；275 个字全部乱序读回，2,100 个 INT32 和量化后 24,576 字节均正确。三类大工程注错后撤回均命中原计划，静态 ORC 撤回时直接复用原机器码。

双钟反馈的 150 步与相同输入的显式事件逐刻一致：7 笔受理、6 笔交付、1 笔复位取消。稳定输出预期出错时第 73 个事件（t=72）即报错；写入最低位反相时交付检查在下一刻的接收沿（t=73）检出 11→10。
