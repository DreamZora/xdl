# R6a.2　M 档中断集中器

按[工程规模计划](../../docs/scale-plan.md)测试分层展开、每实例独立状态、优先选择和更改后的失效范围。这个独立负载有一条可送入上级控制器的聚合 IRQ。这里计数的 1,056 个子实例均来自集中器，未把核或外设重复计入。没有进行同规模整机联调、异步输入同步、物理映射或 STA。

## 行为边界

- [生成器](generate.py)把 1～32 组展开成普通 Xumi。顶层 `IrqTree` 的每个 `groupN` 都使用同一个 `IrqBank` 定义，每组含 32 个同一 [IrqCell](../../examples/irq_scale/IrqCell.xum) 定义的实例。三个定义共用系统时钟上升沿和高有效同步复位。
- 每拍 `eventsN` 的 32 位可以同时产生事件。每路保留一个挂起位，屏蔽期间照常记录，重复脉冲合并。输入是已同步的脉冲，持续为高会持续置位。`bank` 选择一组，`pending` 和 `enabled` 读回其状态。`configure` 为高时本拍将 `mask` 写入该组使能位，1 表示允许。越界读零，写忽略。
- 挂起且启用的源中编号最小者获选，编号为组号乘 32 加组内下标。`winner` 只在 `irq` 有效时有意义，零是合法编号。各组先各自选出一路，顶层再选最小组。`accepted = irq & claim`。非复位沿按沿前值认领并清除该路，配置更新在沿后可见。同拍新脉冲优先于清除。复位清空全部状态，复位沿不计认领。
- 此处认领即清除挂起，没有单独的在服状态或完成命令。R6a.2 的小型 MCU 另行验证处理程序、认领及完成协议。固定优先级允许低优先级长时间等待。

## 怎样判错

[独立模型](model.py)用平坦的整数位图保存全部挂起位和使能位，通过最低有效置位计算唯一获选源。短测覆盖屏蔽、最末和首路同时挂起、写使能与认领同拍、同拍再触发、空认领和复位取消。完整测试对每个输入执行十组独立标记，某输入跨组读回的十位值必须恰为自身编号。随后检查不同组的非对称掩码，最后让所有源同时挂起并按编号逐一清空。只测全挂起再清空会漏掉对称的输入互换。

| 组数 | 独立挂起位 | 子实例 | 完整拍数 | 非复位认领 |
| ---: | ---: | ---: | ---: | ---: |
| 30 | 960 | 990 | 1403 | 963 |
| 31 | 992 | 1023 | 1449 | 995 |
| 32 | 1024 | 1056 | 1495 | 1027 |

32 组另在临时副本注入[三个真实故障](faults.py)。丢失认领同拍脉冲在第 5 拍沿后暴露，交换第 27、28 位在第 10 拍沿后暴露，交换第 27、28 组整组输入在第 202 拍沿前暴露。均核对 `pending` 的期望值、实际值与首次失配采样。故障回放使用所选 Xumi 引擎和两种 RTL。正确设计还分别综合两份网表并逐拍检查。

**给语言设计的反馈**　组数从 30 变到 32 只改一个生成参数，顶层从 258 行增至 274 行。每增加一组，新增 8 行顶层 Xumi、33 个展开子实例和 64 位状态。候选原生重复实例和索引语法应保留 `IrqTree.group27.line28` 一类路径，能追溯到源声明和下标。具备同一类型的输入整组互换仍需独立坐标检查。修改一组的实例数量时，还要验证共享定义无重建、每路状态独立和 32 路边界行为。

## 从仓库根复测

Python 3.10+ 和默认 release 版即可短测。下列命令另生成一份 32 组工程供检查。

```sh
cargo build --release --locked
python3 -m unittest discover -s experiments/irq_scale -t .
python3 -m experiments.irq_scale --compiler target/release/xumi --quick
work=$(mktemp -d)
python3 -m experiments.irq_scale.generate "$work" --banks 32
target/release/xumi "$work/IrqTree.xum" --lib "$work/IrqBank.xum" --lib "$work/IrqCell.xum" --emit sv > "$work/IrqTree.sv"
```

完整验收用 Linux x86-64、GNU time、Icarus 12、Yosys 0.52 和 LLVM 21。`--orc` 选项要求显式 ORC 路径，去掉后只用解释器执行 Xumi。`--banks` 单独检查一个配置。

```sh
cargo build --release --locked --features llvm-orc --target-dir target/r4a-orc
python3 -m experiments.irq_scale --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/irq-scale.json
python3 -m experiments.irq_scale.measure --compiler target/release/xumi --orc target/r4a-orc/release/xumi --json target/irq-scale-measure.json
python3 -m experiments.irq_scale.edits --compiler target/release/xumi --steps 1000 --json target/irq-scale-edits.json
```

[测量](measure.py)分别核对 30、31、32 组的拓扑与 10 ns 主时钟绑定。对 32 组记录第一笔认领、第 4 拍沿前错误定位和全部重放的冷进程时间、峰值内存及常驻会话的首次与复用时间。冷进程包含进程启动和输出传输，单次测量不用于确定自动切换阈值。

[持续编辑](edits.py)先在一个解释器会话切换 30 → 31 → 32 → 31 → 30 组，另开会话执行千次确定性编辑。每个成功编辑执行专用 33 拍激励，逐组读取或认领，逐步比对全新进程对同一输入快照给出的结果。该序列与上表的完整激励分开计数。
