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
