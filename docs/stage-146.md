# 第 146 阶段：用上一拍的输出驱动下一拍

两个执行器先后接受 17 和 34，处理时间不同，34 先完成。接收者只在看到完成信号后才送回应答，并附上刚看到的结果。用 [`xumi bench`](../src/commands/bench/mod.rs) 可以直接在运行期间驱动这类测试，无需预先生成整段输入：

```sh
x=target/release/xumi
d=experiments/stage146
"$x" bench "$d/dispatcher.xum" --plan "$d/return.toml"
```

[公开计划](../experiments/stage146/return.toml)以种子 146 跑 155 拍。51 笔受理，49 笔交付，清空和复位各取消 1 笔。查看 `trace`，第 11 拍沿后出现 `done=1, reply=34`，第 12 拍的输入是 `ack=1, ticket=34`。在启用 LLVM 的程序上追加 `--engine orc`，同一计划、相同初态应生成同样的输入和观测。

已有整段固定输入时仍可用 [`verify score`](stage-134-equivalence.md)、[`contracts`](stage-134-contracts.md) 或普通仿真。这里的反馈输入、计分器和覆盖箱都在仿真器外，不会插入寄存器，也不需要把检查逻辑写进电路。

## 编写一个阶段

计划是一个 TOML 文件。顶层写整数 `seed`，再依次写 `[[phase]]`。每段的 `cycles` 为正整数，`drive` 给出所有非时钟输入。下面节选了执行器测试的随机阶段：

```toml
[[phase]]
cycles = 128
drive = {rst=0, flush=0, issue={choose=[0,1,1]}, lane={choose=[0,1]}, value={range=[101,249]}, delay={range=[0,3]}, ack={when={"prev.done"=1},then=1,else=0}, ticket="prev.reply"}
```

- 使用单时钟、单边沿、同步复位设计。第一拍必须复位，第一段不能读 `prev`。激励同时生效，输入只能读上拍的输入或沿后输出，不依赖其他输入的书写顺序。工程参数、显式库根和镜像沿用普通编译选项。
- 直接写非负整数或十进制字符串，表示端口上的原始位型。超过 TOML 整数范围时用字符串。前拍引用如 `"prev.reply"` 必须等宽。`when` 中的比较全部为真时取 `then`，否则取 `else`；允许嵌套 16 层，未选分支也检查引脚和位宽。
- `choose` 在非空列表中等概率选位置，重复值可加权。`range` 均匀取闭区间；支持跨机器字的数。使用 [SplitMix64 测试向量生成器](../src/commands/bench/drive.rs)，按种子和原始步号生成每拍序列，再按输入名排序为各输入分配独立序列。相同接口、计划与种子可重复，前面删行不会使后续随机值整体移位。
- [绑定时](../src/commands/bench/plan.rs)限制总计 100,000 拍。每拍按一次输入、两次输出和每个计分器一次预期元组，逐字段向上取整到字节，乘总拍数后不得超过 64 MiB。该值是展开预算，未含 JSON、编译器和模拟状态的进程开销。

## 计分和交叉覆盖

```toml
[[score]]
name = "work"
order = "any"
accept = {"in.issue"=1, "before.ready"=1}
deliver = {"before.retired"=1}
expected = ["in.value"]
actual = ["before.reply"]
cancel = {"in.flush"=1}

[[cross]]
name = "turnaround"
axes = ["before.done", "in.issue"]
bins = [[0,0], [0,1], [1,0], [1,1]]
```

至少一个 `[[score]]`。可复用同一张计划检查接口相同的其他实现，也可同时核对多个通道。观测路径为 `in.输入`、`before.输出`、`after.输出`。条件表中的每个引脚都要匹配。预期元组和实际元组长度相同且逐项等宽，例如可将标签与负载一起计分。

1. 复位或可选的 `cancel` 为真时，取消该计分器的全部在途项，当拍不收发。
2. 否则先处理 `deliver`。默认 `order="fifo"` 只比较队首；`any` 允许在途项乱序交付，每次消耗最早匹配的完整元组。重复值只消耗一份。没有匹配项时报告最早在途的预期值及其原始受理拍；若队列为空，报告意外交付，预期为 `null`。
3. 最后按 `accept` 记录新项。同拍替换只交付旧项，不能借用刚发出的请求来解释响应。此计分器针对至少相隔一次采样的事务，不接受零延迟直通。

可选的 `[[cross]]` 使用至少两个不同观测点，`bins` 按坐标顺序列出必须命中的联合取值。可加 `when` 限定采样条件。复位时不统计，非复位时独立于计分器的取消规则。每箱分别给出命中次数和首次命中拍。上例四箱依次为 47、57、16、33 次。

## 缩小故障并重放

把上例的顺序改成 FIFO，原样保留真实响应时长和反馈关系：

```sh
out=$(mktemp -d)
sed 's/order = "any"/order = "fifo"/' "$d/return.toml" > "$out/fifo.toml"
"$x" bench "$d/dispatcher.xum" --plan "$out/fifo.toml" --shrink > "$out/failure.json"
"$x" bench "$d/dispatcher.xum" --plan "$out/fifo.toml" --replay "$out/failure.json"
```

第一次运行退出 1，第 12 拍应交付 17，实际为 34。`trace` 保留原始前缀，`reduced.trace` 只保留源步 1、10、11、12。错误在缩减后第 4 拍重现；`step` 是当前轨迹的序号，`source_step` 和 `accepted_at` 始终是原始步号，从 1 开始。

缩减保留复位和故障行，逐块尝试删除中间步骤，每次从初态重新执行驱动与计分。只有首错计分器、类别、原始步、预期来源及两侧实际比较值都不变才接受。最多尝试 128 次，报告次数和预算使用情况，不保证全局最短。重放从命令行给出的本地设计、计划和引擎重新计算，核对整个原始及缩减报告；不会从报告加载代码或工具。核对的是本次可观察结果，无法判断未被激励触及的源码变化。

| 退出 | 报告含义 |
| --- | --- |
| 0 | `sampled`：每个计分器至少交付一次、无积压且要求的箱都命中。使用 `--replay` 时为 `failed` 且 `reproduced=true`，只表示故障已复现 |
| 1 | `failed`：发现错项或意外交付。按计划中的计分器顺序停在首错，`first` 给出比较值 |
| 2 | `error`：计划或设计无效、引擎不支持、故障报告不匹配等 |
| 3 | `incomplete`：尚有在途项；否则 `uncovered`：至少一组没有交付或有覆盖箱未命中 |
| 5 | `unknown`：未初始化的输出或控制位阻止判定；`first` 给出信号诊断，`trace` 只含此前完成的拍 |

## 验收记录

[检查条件](../experiments/stage146/PROTOCOL.md) `2538fa0a`、独立设备与预期 `627f1c87`、原生入口 `8dc5d9f5`、严格重放和预算 `5163d390`。[公开复测](../experiments/stage146/README.md)在无 Python 和无仓库挂载的环境中验证默认解释器与动态 ORC。故意翻转返回值时，驱动器也会回送错误值 35；独立计分器仍在第 12 拍拒绝。未写 RAM 在第 11 拍报告未知，不会当作空响应。双 RTL 和两级 RTLIL 综合前后每条路径均核对 310 个时刻，四种输出执行测试前后逐字节不变。

[命令回归](../tests/native_bench.rs)另查 257 位负载、下降沿低有效复位、并行计分、重复键拒绝与超预算。用 `cargo test --locked --test native_bench --test native_contracts --test verify_trials`；带 LLVM 的构建另加 `--features llvm-orc`。独立题另见[保留工程](stage-146-hold.md)。
