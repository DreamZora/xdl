# 第 169 阶段：先给每路加缓冲，还是先仲裁？

**要同时接收两路的首项，缓冲放在仲裁前。要切断反压并缩短这份电路的逻辑链，先仲裁再接缓冲和流水。** 同一批 8 位采样帧，用 [`wiring` 步骤表](../experiments/stage169/frame/cut.json)指定组件、参数与先后顺序。生成器直接输出普通 Xumi，不为满足预算自行换方案。

| 采样工程 | 长阻塞可收几项 | 首笔延迟 / 满载间隔（拍） | SV 综合触发器 / 组合单元 | 最长逻辑级数 |
| --- | ---: | ---: | ---: | ---: |
| [先仲裁、直通](../experiments/stage169/frame/direct.json) | 0 | 0 / 1 | 19 / 91 | 17 |
| [先仲裁、切反压、两级流水](../experiments/stage169/frame/cut.json) | 3 | 2 / 1 | 49 / 146 | 12 |
| [先给每路切反压、再仲裁](../experiments/stage169/frame/lanes.json) | 2 | 0 / 1 | 39 / 141 | 18 |
| [先仲裁、单槽换钟](../experiments/stage169/frame/cross.json) | 1 | 4 / 7 | 44 / 113 | 12 |

[分组仲裁器](../stdlib/std/stream/group_arbiter.xum)来自标准根，三个同钟方案不再依赖试用根。相对 `de0d78c8` 的掩码实现，四档各少 8 个通用组合单元，直通和分路缓冲各缩短 2 级。触发器数、1,514 个事件的逐脚记录、各档容量和延迟不变。

时间从沿前接受算到沿前交付。换钟数字仅适用于两时钟同频同相，另以周期比 2:3 和 3:2 核对逐笔结果。面积与逻辑级数包含接收端的帧累加器和独立寄存器。每档[手写基线](../experiments/stage169/frame/hand)和[生成实现](../experiments/stage169/frame/generated)的同格式逻辑成本一致。只有直通档仍有从消费端 `take` 到入口 `ready` 的组合路径。最长链统计的是 Yosys 通用网表逻辑级数，器件上的最慢路径另按 [HX8K 引脚、时钟与回放合同](../experiments/through172/physical/plan.md)检查。

## 选定拓扑，再检查展开结果

从仓库根执行。以下调用只需一个程序和显式源码根。输出重定向到新文件；命令失败时不会交付部分源码。

```sh
x=target/release/xumi
d=experiments/stage169/frame
out=$(mktemp -d)
set -- --library-root stdlib
"$x" wiring plan "$d/cut.json" "$@"
"$x" wiring emit "$d/cut.json" chain "$@" > "$out/frame_path.xum"
"$x" wiring check "$d/cut.json" "$out/frame_path.xum" "$@"
"$x" project "$d/xumi.toml" --matrix --events
```

- `plan` 在内存展开完整链。首项 `candidates[0].steps` 按输入顺序给出步骤坐标、实际特化、来源、域和状态；`contract.checks` 列出具体接收端与预期驱动。它不是行为证明。`emit` 再次核对所选链；`check` 用原步骤表检查手写或修改后的同名结构。若只需比较可行的单段方案和有界行为探测，仍用 [`stream` 合同](stage-150.md)。
- `chain.width` 是单项数据位宽，每个 `step` 给出唯一 `name`、显式逻辑键 `component` 和 `max_state`。默认以 `T = uint[位宽]` 例化；要给宽度值形参 `W`，声明 `"width_param":"W"`。`params` 传非负整数字面量，`zero` 按名称和位宽声明额外绑零输入。形如 `"zero":{"stop":2}` 的 2 指两位，实际驱动为 0。
- 普通段接 `clk`、`rst` 和 `src`、`dst` 两个含 `data`、`valid`、反向 `ready` 的接口。可在一个本地段声明 `lanes`，用这个数作 `N`，由该组件处理数组输入、逐路 `valid/ready/last`、选择结果 `grant` 和 `final_item`。仲裁前每步每路一份，仲裁后每步只一份。有仲裁时，其余步骤将尾标放在额外的最高位，与数据一并传送，不能靠入口当前的尾标解释已经缓冲的项。`grant` 属于仲裁所在域，并不表示缓冲前实际接收或末级实际交付。
- 有一个步骤显式指定 `"crossing":true` 时，必须同时给出独立的 `output_clock`、`output_reset`。该组件接 `clk_src/clk_dst`、`rst_src/rst_dst`；两侧均用上升沿、同步高复位。步骤可以排在仲裁前或后。复位须覆盖两边有效沿，单侧重启和任意跨域实现的正确性不能从接线检查推断。
- 每步预算计入该步所有副本及子实例的[逻辑状态](stage-129.md)，整条路径另核对 `chain.max_state`。例如 `cut` 三段分别占 3、10、20 位；`lanes` 两个槽共 20 位，把槽预算降到 19 时，`plan` 和 `emit` 均拒绝。此时的 `frame_path.spill.src -> frame_path.spill.dst` 表示整步的逻辑边界，不是某一路出错；预算可行时在 `steps[0].instances` 分别查 `frame_path.spill_0` 和 `frame_path.spill_1` 的实际状态。状态不是综合后面积，也不代表物理时序。

从直通改成切反压加两级流水，[手写路径](../experiments/stage169/frame/hand/cut.xum)还要重接仲裁器的 `dst.ready`、两条输出驱动和相邻段。步骤表只新增两段并调整总上限，同钟三档的[调用方](../experiments/stage169/frame/capture.xum)和独立支路不变。双域档显式选择[另一份调用方](../experiments/stage169/frame/capture_cross.xum)，让接收端在新域采样。参数表与自动生成的检查器可能共享同一个错误，所以另设[独立事件模型](../experiments/stage169/frame/oracle.py)和[旁路合同](../experiments/stage169/frame/side.json)。

## 整机通过仍可能漏掉少一个槽

只替换[受限目标](stage-167.md)中的响应路径，在 33 位邮箱后加一个反压槽。手写与生成两版都保留邮箱的 10 个 RTL 端口及顺序。路径逻辑状态为 73 + 34 = 107 位。整机 SV 综合后 708 位触发器、1,628 个组合单元、18 级，相对原工程增加 14 位触发器和 33 个组合单元，最长链不变。

两组时钟日历各 20 笔事务。即使把切断级改成纯旁路，收齐请求、执行、应答和复位处置的记录也完全相同：这台主机只允许一笔远端操作在途。单独把[返回端](../experiments/stage169/response/probe.py)挡住 20 拍才看见差别：

| 同频同相时的返回路径 | 前两次接收沿 | 受阻容量 | 空载首笔 / 满载间隔 |
| --- | --- | ---: | ---: |
| 邮箱后切反压 | 0、7 | 2 | 4 / 7 拍 |
| 错误旁路 | 0、23 | 1 | 4 / 7 拍 |

原合同在 `reply_path.spill.MODE` 查出 2 变成 4；行为在第 16 个电平事件首次出现 `src_ready` 应为 1、实为 0。只拿整机最终数据或吞吐率验收都会漏检。

## 故障定位与复测

[隔离反例](../experiments/stage169/rejections.py)分别交换两路数据和两路就绪信号，分别定位 `spill_0.src.data` 和 `spill_0.dst.ready`。去掉尾标在 `pick.last` 被拒绝；不经邮箱向接收端传有效位触发 `E_CDC`，让仲裁器就绪依赖自己触发 `E_COMB_LOOP`。反之，保持连接却在尾项受阻时提前清零，需要行为检查：第 70 个事件帧和应为 124，实际 41。

[帧流四档](../experiments/stage169/frame/results.json)在 `09ecfb9c` 切换到正式库 `761a26fb`，以 `bb43ba19` 的普通及静态 ORC 程序复测。旧实现用 `de0d78c8` 的输入与记录复验。[回执及整机轨迹](../experiments/stage169/response/results.json)不含该仲裁器，沿用 `4ead3aeb` 的两版隔离验收。手写基线与判据：帧流 `70b74550`、响应 `1fcb60b2` 和 `3a3a2a4c`。原生实现 `deb537b8`。两组工程验收见 `e8afbde7`、`b5b134af`、`613126a7` 和 `85701da0`。从仓库根运行 `cargo test --locked --test wiring_chain --test wiring_cli --test wiring_stream`；按[帧流](../experiments/stage169/frame/README.md)和[响应](../experiments/stage169/response/README.md)命令复验独立日历、故障恢复、解释器、静态 ORC、双 RTL 和两级 RTLIL 综合前后结果。
