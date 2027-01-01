# 让下一次激励取决于刚看到的输出

已有固定向量用 `--sim` 或 `--events`。需要等待应答、停钟或逐笔计分，用 `xumi bench`。测试文件与可综合设计分开。以下命令从技能根目录执行，`x` 指向目标程序。

## 复现停顿时漏清零

把下面的测试保存为 `clear.xumb`。这是独立的**试用测试语法**，不要写进 `.xum`。tick 0 建立低电平，1 复位，3 计数，5 停采并按刚才的计数发出清零。

```xumb
trace true
clock clk period 2 high 1 first 1
driver idle { drive clear=0 drive take=0 }
phase 2 { use idle drive rst=1 on rising(clk) expect after.q==0 }
phase 2 { drive rst=0 drive clear=0 drive take=1 on rising(clk) expect after.q==1 }
phase 2 {
    drive rst=0 drive take=0
    drive clear=prev.q == 1 ? 1 : 0
    on rising(clk)
    expect before.q==1 & after.q==0
}
```

```sh
"$x" bench assets/pair/counter.xum --test clear.xumb
"$x" bench assets/pair/fault/counter.xum --test clear.xumb --shrink > failed.json || test "$?" = 1
"$x" bench assets/pair/fault/counter.xum --test clear.xumb --replay failed.json
```

正常版返回 `sampled`，`checks=[1,1,1]`。故障版在 `first.tick=5` 的 `after.q` 应为 0，实为 1。重放返回 0 且 `reproduced=true` 表示**仍有故障**。修复后用同一测试直接运行，不带 `--replay`。

同一测试也可保存为显式 `clear.toml`，改用 `--plan clear.toml`。旧版单时钟计划保留 `cycles`；不要把它与 `version=2` 的 `ticks` 混写。

```toml
version=2
trace=true
[clock.clk]
period=2
high=1
first=1
[driver.idle]
clear=0
take=0

[[phase]]
ticks=2
use=["idle"]
drive={rst=1}
on="rising(clk)"
expect={"after.q"=0}

[[phase]]
ticks=2
drive={rst=0,clear=0,take=1}
on="rising(clk)"
expect={"after.q"=1}

[[phase]]
ticks=2
drive={rst=0,take=0,clear={when={"prev.q"=1},then=1,else=0}}
on="rising(clk)"
expect={"before.q"=1,"after.q"=0}
```

## 多时钟和事务

- 所有时钟各声明一次。每段给齐非时钟输入，含复位，不能重叠驱动。用 `stop clk_dst` 冻结该段的电平和相位。输入 `prev.*` 只读前一 tick 的输入或沿后输出；首段不能读。
- 同一 tick 的所有时钟一起更新。看 `in.*` 输入、`before.*` 沿前输出、`after.*` 沿后输出。等待用 `on rising(clk) until before.ready==1`，段长是超时上限，单位为 tick。
- 源和接收端分别采样，例如下面的片段。按序用 `fifo`，乱序按第一字段标识用 `id`，按完整元组用 `any`。每个 tick 先取消，再在指定沿核对已有交付、检查期限、记录新受理。需要在复位时取消就显式写 `cancel`。
- 长测试省略 `trace true`。退出 1 查 `first`，2 查输入或重放错误，3 表示积压或覆盖不足，5 表示未知位阻止判断。不要把未触发当通过。缩减后的 `step` 从 1 计，`source_step` 和 `accepted_at` 仍指向原计划。

```text
score payload {
    accept (in.data_in) on rising(clk_src) when in.valid_in==1 & before.ready_in==1
    deliver (before.data_out) on falling(clk_dst) when before.valid_out==1 & in.ready_out==1
    order fifo
    cancel in.rst_n==0
    timeout 51
}
```
