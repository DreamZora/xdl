# 第 178 阶段：多时钟反馈测试台

要让接收端等到有效数据再应答，或只在特定时钟沿核对握手，可用 `xumi bench`。显式计划和试用语法共用同一个执行器。**测试文件与硬件模块分开**：它们不会给设计添加激励逻辑、计分寄存器或时钟。

```sh
d=experiments/stage178
xumi bench examples/elastic/next.xum --plan "$d/syntax/elastic.toml"
xumi bench examples/elastic/next.xum --test "$d/syntax/elastic.xumb"
xumi bench examples/storage/async_fifo.xum --test "$d/domains/acquire.xumb"
xumi bench examples/blink/compare/Blink.xum --plan "$d/blink.toml"
```

可追加 `--engine orc` 选择启用 LLVM 的程序；默认 `interpreter`，显式选择不回退。工程依赖和参数沿用普通的 `--lib`、`--library-root`、`-P` 等选项。已有[单钟周期计划](stage-146.md)继续用无 `version` 的 TOML，与 `version=2` 的事件计划分开。

## 让两个时钟一起推进

下面是[独立采集测试](../experiments/stage178/domains/acquire.xumb)的节选。源时钟上升沿每 2 tick 一次，目的时钟下降沿每 5 tick 一次。停钟期间源仍可发送；接收端恢复时按**前一个 tick** 的有效信号决定是否接收。

```text
clock clk_src period 2 high 1 first 1
clock clk_dst period 5 high 2 first 1
driver offer { drive rst_n=1 drive valid_in=1 drive ready_out=0 }

// 等下面这个样本被接受，最长再等 20 tick。
phase 22 { stop clk_dst use offer drive data_in=55 }
phase 20 {
    drive rst_n=1 drive valid_in=1 drive data_in=55
    drive ready_out=prev.valid_out
    on rising(clk_src)
    until before.ready_in==1
}
```

- 每个时钟输入恰好声明一次。tick 0 建立全部低电平；首个上升沿在 `first`（默认 1），此后每 `period` 个 tick 出现一次，高电平长 `high`。要求 `first>0` 且 `0<high<period`。段内 `stop` 冻结指定时钟的电平和距下次翻转的剩余时间。时序约束不驱动测试。
- 每段为所有非时钟输入赋值，含复位。可复用 `driver`，用 `use` 引入；同一输入的两路驱动即使值相同也拒绝。具名驱动必须非空且实际被引用。初始化、置位和释放由测试显式安排，复位极性、同步或异步语义由硬件决定。
- 每个 tick 先按原步骤号和上一次观察求出所有输入，再把**全部时钟和输入作为一次事件**交给[原生事件引擎](../src/sim/events.rs)。`before` 是当前输入下、各域旧状态稳定后的输出；`after` 是所有受影响状态统一提交后稳定的输出。`in` 读取本次非时钟输入。`prev` 只用于驱动，选择前一 tick 的非时钟输入或沿后输出，首段不可读。当前时刻不做反馈迭代。
- 固定值、`choose`、`range` 和条件式沿用[原有按种子取样](stage-146.md#编写一个阶段)。可驱动超过机器字的无符号位型，TOML 整数放不下时使用十进制字符串。未选分支同样绑定端口和位宽。
- 每段 `ticks` 为正数。`on` 限制本段 `expect`、`until` 的观察点，不限制驱动或其他计分器。不写 `on` 时逐 tick 观察。`expect` 任一条件不满足立刻失败；一整段没有观察点则记未覆盖。`until` 在条件全真时结束当前段，最后一刻仍未满足则超时。脚本和 [TOML 对照](../experiments/stage178/domains/acquire.toml)可直接互查。

## 检查事务而非最终值

```toml
[[score]]
name = "samples"
order = "fifo"
accept_on = "rising(clk_src)"
accept = {"in.valid_in"=1,"before.ready_in"=1}
expected = ["in.data_in"]
deliver_on = "falling(clk_dst)"
deliver = {"before.valid_out"=1,"in.ready_out"=1}
actual = ["before.data_out"]
cancel = {"in.rst_n"=0}
timeout = 51
```

1. 每个 tick 先判断该计分器的 `cancel`。若为真，取消其全部在途项，跳过当次收发。多域没有隐含的全局复位；只有写明的取消条件才会清空账本。
2. 在 `deliver_on` 的指定沿且 `deliver` 成立时，先从旧账本取一项核对。默认 `fifo` 检查队首，`any` 消耗最早匹配的完整元组，`id` 按元组第一字段查找，再核对其余字段，未交付的标识不可重复。元组非空且对应字段等宽。
3. 检查仍未交付的最早一项。可选的 `timeout` 是正 tick 数，停钟也计时；第 51 个 tick 交付有效，过了该观察点仍未交付就失败。最后在 `accept_on` 指定沿且 `accept` 成立时记录新项。此计分器检查至少跨一次观察的传输；同刻替换不能拿新请求解释旧响应。
4. [交叉覆盖](../experiments/stage178/syntax/elastic.toml)独立计数，用 `on` 和 `when` 限定观察点，若要排除复位请显式写入条件。每个箱须命中。未知值不当成 0，也不会让无关端口阻断测试：条件合取已有确定的假则不触发，实际所需引脚未完全初始化则返回未知。

## 定位并缩减

```sh
d=experiments/stage178
work=$(mktemp -d)
sed 's/order = "id"/order = "fifo"/' "$d/dispatch.toml" > "$work/fifo.toml"
set -- bench experiments/stage146/dispatcher.xum --plan "$work/fifo.toml"
xumi "$@" --shrink > "$work/failure.json" || test "$?" = 1
xumi "$@" --replay "$work/failure.json"
```

在这个反例中，先发出的 17 还在执行，34 已经返回；按 FIFO 检查应在 tick 15 报首错。报告的 `tick` 从 0 计，`step` 从 1 计；`source_step` 是原计划的步骤，跳过 `until` 的剩余预算不会重排后续步骤。计分器的 `accepted_at` 指向原计划中的受理步骤。

`--shrink` 保留首段和故障行，尝试从其间删去区间。每次从初态重新执行时钟、反馈和账本，只保留同一首错及原始事务。报告的 `cuts` 为原步骤的左闭右开区间。上限 128 次、按声明总长预扣 4,000,000 tick；预算不足时可保留原长度，不保证最短。`--replay` 重新运行命令行指定的本地设计和测试，核对计划摘要、首差、计数、轨迹与缩减结果；不会从报告启动外部程序。相同观察不能证明未激励的源码无变化。

| 退出码 | 查看报告 |
|---|---|
| 0 | `sampled`：本次采样符合计划。重放时为 `failed` 且 `reproduced=true`，表示原错误仍能复现 |
| 1 | `failed`：断言、超时、标识冲突或交付出错，查 `first` |
| 2 | `error`：设计、计划、引擎或重放不符 |
| 3 | `incomplete`：仍有在途项；或 `uncovered`：有未观察断言、无交付计分器或未命中箱 |
| 5 | `unknown`：所需的值尚不确定 |

默认只汇总各段检查次数、交付、取消、积压与覆盖。长固定激励只需保留当前引脚和模拟状态，沿后检查直接读已稳定的输出槽；观察沿前、反馈、计分等按需要求取两相。计划最多声明 2³⁰ tick，不按拍展开。显式 `trace=true` 才保存每步输入和前后输出，最多 100,000 步，按端口、位宽与名称估算 64 MiB，未完全初始化的输出为 `null`。在途计分元组另按实际积压估算 64 MiB。这是资源预算，不是总进程 RSS。

## 验收范围

- [预登记](../experiments/stage178/README.md)与[独立参考](../experiments/stage178/domains/README.md)给出全部预期。50 MHz 分频到 2 Hz 时每半周期为 12,500,000 个业务上升沿。第 12,499,999 / 12,500,000 / 25,000,000 沿分别应灭、亮、灭；另一次中途复位须重启计数。整次 100,000,020 tick，不能用缩小参数或预展开的轨迹替代。
- [异速互连和采集流](../experiments/stage178/domains/check.py)对照手写驱动、独立账本、显式事件、双 RTL 和两级 RTLIL。检查停钟、同时沿、重复、迟到、取消、漏交、未知和未触发，比较只改测试前后的硬件输出。
- [技能示例](../.agents/skills/xumi/references/bench.md)由[隔离检查](../experiments/stage178/check.py)直接抽取，交叉重放两种写法。短测：`cargo test --locked --bin xumi --test native_bench --test bench_events --test mutants`。长测按[两引擎命令](../experiments/stage178/README.md#复跑入口)运行。
- 这些是公开验收判据，不是四轮通过记录。测试语法和具名驱动为验证侧候选，不改变可综合设计语法或标准库。数字模型按逻辑时刻核对，不能预测异步物理窗口。
