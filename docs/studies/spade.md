# Spade 的时序契约与跨域边界

依据 [Spade 0.21.0 发布记录](https://blog.spade-lang.org/v0-21-0/)（2026-11-12）、同标签源码与公开手册做静态分析。未运行外部编译器，也未比较性能。Xumi 可以从中借鉴如何检查值的就绪时间、区分跨域传输的丢失条件，以及如何把失败波形映回设计意图。

## 从类型检查追到寄存器输出

Spade 以 `fn` 描述纯组合运算，`entity` 允许显式状态，`pipeline` 另外声明延迟。普通实体遗漏寄存器的时钟会收到[指出缺失位置和补法的诊断](https://github.com/spade-lang/spade/blob/v0.21.0/spade-tests/src/snapshots/spade_tests__hir_lowering__entity_cannot_have_reg_with_implicit_clock.snap)。在 0.21.0 的流水线内，省略时钟会选中流水线的首个参数。[时钟类型反例](https://github.com/spade-lang/spade/blob/v0.21.0/spade-tests/src/snapshots/spade_tests__typeinference__clock_must_be_of_type_clock.snap)同时标出了误用处和整数声明处。这种双位置诊断适合代理定点修改。

[寄存器生成代码](https://github.com/spade-lang/spade/blob/v0.21.0/spade-mir/src/codegen/mod.rs#L1378-L1411)把复位条件放在时钟上升沿触发的块内，条件为真时优先载入复位值。初值另发出 `initial` 块。此处可确认同步复位，不能由此推断具备停钟时异步断言、双沿触发或透明锁存能力。[Xumi 时钟设计](../clocking.md)将这些行为分开验收。多域情形还应保留显式域名，避免调换参数后改变隐含时钟。

## 跨域时能丢什么

[标准库 CDC 源码](https://github.com/spade-lang/spade/blob/v0.21.0/spade-compiler/stdlib/cdc.spade)提供几种保障不同的接口。时钟类型检查本身不足以证明跨域数据安全。

| 接口 | 0.21.0 的限制 | 在 Xumi 中容易发生的误用 |
| --- | --- | --- |
| `sync2_bool` | 两级采样可能漏掉短脉冲。泛型 `sync2<T>` 标为 `unsafe`，不保证多位整体一致 | 把计数到期脉冲直接送入慢时钟域 |
| `handshake<T>` | 源事件须单拍且间隔够长。源码警告连续或过密输入的行为不可预测 | 把无接收反馈的脉冲接口当成可连续写入的队列 |
| `sync_wide<T>` | 借助保持数据和往返确认传递一致的宽值，允许跳过中间值 | 将状态快照接口用于每笔都须送达的交易流 |

## 位宽、流水线与存储器

[类型级运算](https://docs.spade-lang.org/type_level_ops.html)以无限范围整数计算宽度。寻址 N 个元素应计算最大索引 N−1 的位数。占用计数若包含满状态，则必须能表示 N。例如深度 8 需要 3 位地址和 4 位占用数。[Blinky 示例](https://docs.spade-lang.org/blinky_hw.html)里普通加法会扩位，写回需显式截断。Xumi 可保留 `+&` 与 `+%` 来区分意图，同时独立检查连接宽度。

[静态流水线](https://spade-lang.org/)按级插入对齐寄存器，过早读取子流水线结果会报错。[测试](https://github.com/spade-lang/spade/blob/v0.21.0/swim_tests/test/pipeline_ready_valid.py)逐级核对气泡和反压传播。[动态流水线手册](https://docs.spade-lang.org/reference/dynamic_pipelines.html)仍明确警告，条件寄存器与嵌套子流水线重叠时存在正确性风险。Xumi 在定义停顿传播和外部写入条件前，应拒绝这种组合，防止同一笔交易重复触发写入。

[0.21.0 的存储器设计](https://blog.spade-lang.org/v0-21-0/)将端口数量、读写能力与延迟显式建模，解决逐拍重算所有寄存器难以描述局部写入的问题。Xumi 应避免直接把大数组展开成逐元素 `next`。另可参考[仿真指南](https://docs.spade-lang.org/simulation.html)中 Surfer 对 Spade 类型的还原，在错误报告中同时给出波形原值和源类型。

## 建议新增的验收用例

1. **跨域事件**　将 [Blink](../../examples/blink/next.xum) 的到期事件送往更慢的时钟。用两个目的沿之间的短脉冲证明电平同步可能漏采。改用可施加反压的交易接口，核对每个被接受的序号仅出现一次。
2. **停顿与气泡**　给[流水线](../../examples/pipeline/next.xum)增加停顿能力，再接[弹性缓冲](../../examples/elastic/next.xum)。注入气泡并连续阻塞两拍。核对阻塞期间载荷稳定，解除后按序交付，首错报告级号、有效位、数据与源位置。
3. **存储器边界**　将[两项 FIFO](../../examples/fifo2/next.xum)扩至深度 8 和 9。分别检查地址、占用数、满时同拍出入与同址读写返回值。对照综合结果确认推断出的存储器类型，并记录复位方式。
