# Xumi 时钟与复位设计

触发行为见下文。周期、派生关系、板级 I/O 和实际受检路径见[时序约束与分析设计](timing.md)。[Rust 版主钟检查](stage-6c.md)支持 `@period(20ns)`、`timing` 和 `.xumt`。这些约束不决定触发沿，也不生成仿真激励。

只有组合路径、没有采样域或锁存器时，顶层可用一个 `clock` 输入[约束 I/O](../.agents/skills/xumi/references/clocking.md#用参考钟约束组合路径)。`--sim` 与默认工程测试只传非时钟输入；每行独立求值，无沿前状态。`--events` 仍需逐行提供包括参考钟在内的所有输入电平。有采样域时，额外的时钟输入不能在隐式仿真中忽略。

`next` 只写下一状态。触发事件放在外层，寄存器在同一个有效沿读取旧值，再一起提交。把一个写入点的触发条件写在一个地方，避免每条方程各自选时钟。下表中的触发方式在 Rust 与 Python 单模块实现中均可用。单域示例在触发条件后显式写出同步复位，例如 `sync falling(clk) reset low(rst_n)`。

| 要描述的硬件 | 写法 | 观察时刻 |
| --- | --- | --- |
| [上升沿触发](../examples/clocks/rising.xum) | `sync rising(clk)` | 0 → 1 |
| [下降沿触发](../examples/clocks/falling.xum) | `sync falling(clk)` | 1 → 0 |
| [单个状态双沿更新](../examples/clocks/both.xum) | `sync both(clk)` | 两种边沿都更新同一个状态。可用 Rust `--events` 或加 `--sim-rtl` 导出行为 RTL，默认导出报 `E_TARGET` |
| [高电平](../examples/clocks/high.xum)或[低电平](../examples/clocks/low.xum)透明 | `latch high(gate)` 或 `latch low(gate)` | 打开期间输入变化就传到输出，关闭后保持 |
| 带使能的触发器 | `next q = enable ? d : q` | 仅在所属域的有效沿采样，复位优先 |

[同钟正负沿各采一次](../examples/clocks/phases.xum)保留两份独立状态。把它们写入同一个寄存器会产生多驱动。使用专用 DDR 端口时还要定义输出对齐和延迟，参考 [AMD IDDR 模式](https://docs.amd.com/r/en-US/am010-versal-selectio/IDDR-Modes)。透明锁存的电平行为可参考 [AMD LDCE](https://docs.amd.com/r/2026.1-English/ug953-vivado-7series-libraries/LDCE)。本实验只定义干净的 0/1 时钟，不用 RTL 的 X/Z 边沿规则推导真实硬件行为。

锁存器用 `follow q = d` 表示电平有效期间的跟随。当前一个模块可包含一个透明锁存块，门控输入接受 `bit` 或 `clock`。不在锁存块中写 `next`，未定义输出会报错。当前尚不能在同一模块混合锁存块和寄存器块。

## 外部测试台的复位与时钟调度

在[异步断言与存储写沿重合的反例](stage-78state.md)中，先稳定数据和使能，同一仿真时刻先断言异步复位，再用 `#0` 分隔，随后同时更新所有时钟，等非阻塞更新完成后观察。对这组 Yosys 转写和 Icarus 回放，单次拼接赋值可能让写沿先看到旧门控，提前一个完整时间单位又会漏检删除门控的故障。保留两种反例验证测试台的判错能力。这是外部数字回放约定，Xumi `--events` 仍用一个事件，物理时序需独立核验。

## 单钟层次复位

Rust [N1b.1](stage-n1b1.md) 支持具名域的 `reset async high(rst)` 和 `reset async low(rst_n)` 直接跨层连接。父子域名和端口名可不同。时钟及复位须直接绑定到所在域的对应输入，采样沿、复位方式、有无复位和极性须相同。组合子模块可照常连接。跨域释放见下节。

[三级流水线](../examples/async_hierarchy/Pipeline.xum)把同一个复位送往两个子实例和父寄存器。`--events` 在没有时钟沿时也能观察复位。撤销本身不采样数据。有效沿与复位断言同一事件时，复位优先于更新和使能。仿真未建模恢复和移除时间，L0 主钟绑定不能代替这些检查。

## 多时钟层次与同步释放

Rust [8c](stage-8c-rust.md) 允许在一个 `sync` 块中实例化具名多域模块。[Relay](../examples/stage8c/Relay.xum) 把队列放在 `ingress` 块，`clk_src` 和 `clk_dst` 分别连到两个父域。放置实例的块必须属于实际连接的父域之一。每个普通数据端口在其对应的父域中检查，因此队列的 `ready_out` 可以读取稍后声明的接收端实例，而源域不能直接读取目的域的 `valid_out`。两个独立的时钟输入禁止合并。一个时钟的上、下降沿可分别驱动两个域，L0 只记一个物理引脚。

`reset async_sync` 在每个用到它的顶层域生成一条释放链。外部断言立即复位，撤销后每域独立保持两个本地有效沿，从第三沿开始采样。释放期间重新断言会重新计数。子模块通过额外的内部复位脚接收本域已经同步的高有效复位，层数不会延长释放时间。原 Xumi 接口及顶层外部极性保持不变。

## 跨域协议的选择

稳定的独立电平用 `sync_level`。每个已接收的事件都需要交付时，用[事件桥](../examples/storage/event.xum)。携带数据且需要排队时，用[异步 FIFO](../examples/storage/async_fifo.xum)。这两个通道要求源和目的使用不同的时钟、共同异步断言复位。各自同步释放并看到对端启动后才开放交易。复位会中止在途交易。详见[跨域握手与验证边界](storage.md#两个时钟如何交付)。

## 具名域写法

[LevelBridge](../examples/clocks/level.xum) 在源域上升沿采样，目的域下降沿接收一个保持足够久的电平。

```text
module LevelBridge(
    in clk_src: clock, in clk_dst: clock,
    in rst_src: reset, in rst_dst_n: reset,
    in data_in: bit @src, out held_out: bit @src, out seen_out: bit @dst
) {
    domain src = rising(clk_src) reset sync high(rst_src)
    domain dst = falling(clk_dst) reset async_sync low(rst_dst_n)

    sync src {
        reg held: bit = 0
        next held = data_in
        drive held_out = held
    }
    sync dst {
        sync_level sampled = held
        drive seen_out = sampled
    }
}
```

- `domain` 写在常量后、所有 `sync` 块之前。每个域恰好一个同名块。块内依次声明 `reg`、`sync_level`、`let`，再写 `next` 与 `drive`。信号名在整个模块唯一。具名域采用 `next` 语法，首轮 `clocked`、`step` 继续用于单域对照。
- 控制端口用 `clock` 和 `reset`，数据端口用 `@域名`。域内 `drive` 仍是组合连接。将上例改成 `drive seen_out = held` 会得到 `E_CDC`，即使把读操作藏进条件或取反也一样。
- `sync_level` 只能读取另一域的普通 `bit` 寄存器名，或一个外部 `in pin: bit @async`。源寄存器可在后面的块声明。目的端只能看到第二级。同一来源在同一目的域内应复用一次同步结果。工具不接受整条总线、同域信号、组合别名或普通数据端口。不检查源电平是否维持足够久。Rust 的顶层 `@async` 输入可先用目标域的 `sync_level` 采样，再把结果传给同域子模块。直接把原始异步引脚接给子模块数据口会报 `E_CDC`，见 [R8 顶层](../examples/r8/R8Top.xum)。
- `reset none` 禁止写寄存器复位值，首次有效写入前值无保证。`reset sync high(rst)` 在指定有效沿同步复位。单域简写 `reset high(rst)` 含义相同，兼容首轮的 `bit` 复位输入。复位值不等于上电初值。
- Rust 还支持[直接异步复位](../experiments/stage6b/fixtures/async_high.xum)，例如 `reset async high(rst)`。断言立即生效，撤销后第一个有效沿恢复采样。没有内置释放同步器。使用时须另外检查恢复与移除时间。同步复位和直接异步复位各自的输入专属于一个域。
- `reset async_sync low(rst_n)` 异步断言、两级同步释放。同一外部复位可以相同极性送到不同域，释放链按域独立。所有复位方式均可选 `high` 或 `low`。两种异步方式和 `sync_level` 均要求目的域只有一个有效沿。`--events` 要求有状态域在首个有效沿之前或当沿已断言过 `async_sync`。可写存储即使只有 `read_now` 也受此限制，纯组合 ROM 没有时序状态。复位与写沿相遇时的要求见[存储与镜像](storage.md#rust-存储与镜像)。

上例假设目的端已复位，源端稳定为 1，外部复位在两沿之间撤销。下表在各次有效沿处理完毕后观察。停钟不会增加有效沿计数。

| 撤销后的目的下降沿数 | 0 | 1 | 2 | 3 | 4 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 本域复位有效 | 1 | 1 | 0 | 0 | 0 |
| 电平同步第一级 | 0 | 0 | 0 | 1 | 1 |
| `seen_out` | 0 | 0 | 0 | 0 | 1 |

第二个下降沿提交复位释放，业务寄存器在该沿仍读到有效复位。第三个沿开始采样，第四个沿才能在输出看见 1。途中再次断言会立即清零并重启这段释放过程。

## 时钟域的边界

- 单时钟简写保留。具名域绑定时钟输入、采样边沿、复位来源、极性和释放方式。参数与常量不属于任何时钟域。普通信号不能作时钟，时钟不能当数据使用。多域数据端口必须标明所属域，不能按首次使用猜测。参考 [Veryl 域标注](https://doc.veryl-lang.org/book/05_language_reference/15_clock_domain_annotation.html)。
- 频率相同、名称相近、共用复位信号均不能证明两个域同步。多个边沿在相同仿真时刻触发时，先取样所有旧值，再同时提交。这是数字调度规则，同刻的物理跨域采样不保证取得旧值。Rust 事件仿真按输入行确定同一时刻，独立采样各域，再一起提交。
- Blink 的分频脉冲用作使能，`CLK_HZ` 仅参与计算分频数。[SpinalHDL 的父级使能可能屏蔽同步复位](studies/spinalhdl.md)。Xumi 在有效沿上让复位优先于业务使能，释放链直接使用目的时钟。真正停钟时没有有效沿。真实的派生时钟、门控、时钟切换需另行定义来源、相位、周期、占空比、目标原语及约束。普通布尔逻辑没有这些信息。
- 同步复位在有效沿采样。外部异步复位需要按目的域分别处理释放，停钟仍可断言，停钟时不应提前释放。参考 [AMD 复位同步器](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_ASYNC_RST)。
- 两级同步器只用于能保持足够久的独立单位电平。短脉冲需要事件协议，相关多位数据需要握手或异步 FIFO。参考 [AMD 单位同步器](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_SINGLE)及[独立位数组的限制](https://docs.amd.com/r/en-US/pg382-xpm-cdc-generator/XPM_CDC_ARRAY_SINGLE)。

## 如何复查

从仓库根运行 [6b 逐事件重放](stage-6b.md)。第一条 `xumi` 命令检查 59 个事件，包括未知输出和停钟断言。完整交叉验收需要 Icarus 与 Yosys。

```sh
cargo build --release --locked
target/release/xumi examples/clocks/level.xum --events examples/clocks/level.jsonl
target/release/xumi examples/clocks/level.xum --emit sv
python3 -m experiments.stage6b --compiler target/release/xumi
```

保留 Python 对照原型的检查。前两项只需 Python，后两项使用 Icarus Verilog 与 Yosys。

```sh
python3 -m experiments.syntax examples/clocks/level.xum
python3 -m experiments.syntax examples/clocks/both.xum --sim-rtl
python3 -m experiments.syntax.check_edges
python3 -m experiments.syntax.check_clocks
```

[触发与锁存](../experiments/syntax/check_edges.py)、[双钟轨迹](../experiments/syntax/check_clocks.py)和[前端负例](../experiments/syntax/test_domains.py)分别检查以下边界。

1. 非活动沿及两个沿之间改变数据，边沿寄存器保持，打开的锁存器跟随。禁能与复位同时出现，复位获胜。
2. 同钟正负沿写入同一寄存器、跨域条件和别名、未标域的多钟端口、复位被当作数据均要定位到源码。
3. 目的时钟停止时断言、解除复位。恢复时钟后检查同步释放和数据延迟，源和目的同时采样时读取旧值。两个采样沿之间完整出现的脉冲会漏掉。
4. 常规 RTL 仿真和逻辑综合只能检查数字行为和结构。亚稳态、恢复与移除时间、时钟偏斜、脉宽、物理布局和时序收敛需由目标工具另验。
