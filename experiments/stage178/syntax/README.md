# 同一笔受阻交付，两种测试写法

[elastic.xumb](elastic.xumb) 和 [elastic.toml](elastic.toml) 都让[单槽缓冲](../../../examples/elastic/next.xum)接受 42，先阻塞一拍，再根据上个时刻的 `valid_out` 拉高 `ready_out`。从仓库根用同一个程序运行：

```sh
d=experiments/stage178/syntax
w=$(mktemp -d)
xumi bench examples/elastic/next.xum --test "$d/elastic.xumb" > "$w/test.json"
xumi bench examples/elastic/next.xum --plan "$d/elastic.toml" > "$w/plan.json"
cmp "$w/test.json" "$w/plan.json"
```

按时钟的初始低电平推导结果，下表不含无有效沿的行。计分依据是沿前的握手，不能用沿后已经更新的槽状态解释上一笔交付。

| tick | 输入有效 / 出口就绪 | 沿前行为 | 沿后状态 |
| ---: | --- | --- | --- |
| 1 | 0 / 0 | 同步复位 | 空 |
| 3 | 1 / 0 | 接受 42 | 满，值为 42 |
| 5 | 0 / 0 | 阻塞，不能交付 | 仍满，值仍为 42 |
| 7 | 0 / 1 | 交付 42，距离接受恰好 4 tick | 空 |

`payload` 应接受、交付各一次，既无取消也无积压。排除复位，`flow` 的三个组合各命中一次。把最后一段的 `before.data_out == 42` 改为 `before.data_out == 43` 应在 tick 7 失败；在同段再加一条 `drive ready_out = 1` 则须在运行前因重复驱动被拒绝。使用原文件应恢复。

## 测试语法候选

测试文件与设计分开，入口为 `--test`，不把测试语句加入可综合模块。每份文件描述一个测试，使用 Xumi 词法和 `//` 注释，不加分号。写法经[测试语法前端](../../../src/commands/bench/syntax.rs)转成第 2 版计划数据，端口绑定、事件推进、反馈、计分和缩减由两个入口共享。

- `seed 178`、`trace true` 分别设置种子与完整轨迹，默认 0 和 false。十进制数可用下划线分组，激励和预期位型可超过 64 位。
- 每根时钟单独写 `clock clk period 4 high 2 first 1`。时钟从低电平开始，`first` 默认 1。单位是逻辑 tick，不从时序约束推断。
- `phase 16 { ... }` 按声明顺序执行。段内各 `drive` 同时生效。用 `stop clk` 暂停指定时钟，多个时钟分别写一条。驱动可用常数、`prev.value`、`choose(1,2,3)`、`range(1,7)` 或 `prev.done == 1 ? prev.reply : 0`。反馈只能读取上一时刻的输入或沿后输出。
- `driver idle { drive valid_in = 0 drive data_in = 0 }` 定义可复用驱动。段内 `use idle` 与其他赋值同时生效，不能覆盖已有驱动或把时钟当普通输入驱动。参考[采集测试](../domains/acquire.xumb)。
- `expect after.q == 1` 要求每个观察点都满足条件；`until before.ready == 1` 在条件满足时提前结束该段，段长度变为期限。可用 `on rising(clk)` 或 `on falling(other)` 限制此段的观察点。多个相等条件用 `&` 连接。条件引用 `in.输入`、`before.输出` 和 `after.输出`。
- `score` 中，`accept` 的元组是接收时保存的预期，`deliver` 的元组是交付时拿来比较的实际值，分别指定采样沿和 `when` 条件。按序、任意顺序和按首字段标识配对分别写 `order fifo`、`order any`、`order id`。取消和超时分别用 `cancel` 条件、`timeout` 的 tick 数声明。
- `cross` 用 `axes` 列观测点、`bins` 列要覆盖的元组。可选 `on` 指定采样沿，`when` 指定采样条件。每段、每个计分器、每组覆盖各自绑定条件；不要把上一段的采样沿当作下一段的默认值。

对[双槽反馈](../dispatch.toml)，下面的片段对应等待交付 17 的那一段。两条反馈都使用同一时刻已完成的观察：

```text
phase 12 {
    drive rst = 0
    drive flush = 0
    drive issue = 0
    drive lane = 0
    drive value = 0
    drive delay = 0
    drive ack = prev.done
    drive ticket = prev.reply
    on rising(clk)
    until before.retired == 1 & before.reply == 17
}
```
