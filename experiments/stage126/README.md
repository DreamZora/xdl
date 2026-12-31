# 126　用同一类端点交付结构化载荷

[命令派发](dispatch/dispatch.xum)把两路命令送到执行和审计端。只用原生程序，显式指定冻结试用根：

```sh
d=experiments/stage126
target/release/xumi "$d/dispatch/dispatch.xum" --library-root "$d/lib" --sim "$d/dispatch/short.jsonl"
```

第 2、3 拍依次接受 13 和 5。第 7 拍只有执行端接收 13；第 8 拍审计端补收 13，沿后两端都能看到 5。第 9 拍交付 5，两个输出都清空。

## 组件合同

`import trial.stream`。每个调用方在本地声明 `interface Link { out data: Job, out valid: bit, in ready: bit }`，把自己的具体类型显式绑定为 `T`。组件之间用 `connect` 连接；接线不插拍。设 `B = $packed_width(Job)`。各组件都要传 `clk`、`rst`。上升沿同步高复位，清空全部状态、取消未交付项，复位沿不计交付，不组合屏蔽沿前引脚。首次复位后非复位沿按沿前 `valid & ready` 传输；源在受阻期间保持有效和数据。无效输出数据为零。

| 组件 | 接口和行为 | 声明状态 |
| --- | --- | --- |
| [slot](lib/trial/slot.xum) | `src → dst`，无直通，满可同沿换入 | B+1 位 |
| [fifo](lib/trial/fifo.xum) | `src → dst`，D 个寄存槽，D 为正整数、默认 3。无直通，最早下一沿交付，满可同沿换入。输出 `used: uint[$uint_bits(D)]` | D×B + `$uint_bits(D)` 位，弹出时移位，不推定 RAM |
| [pipeline](lib/trial/pipeline.xum) | `src → dst`，N 级弹性槽，N 为正整数、默认 2。输入 `stop: uint[N]` 的位 i 仅阻止第 i 级接收，不撤销已有输出；0 为靠近 src 的一级。无停顿时输入沿后第 N 个沿交付 | N×(B+1) 位，逐级组合反压 |
| [merge](lib/trial/merge.xum) | `a, b → dst`，直通不缓存，另输出 `source_b: bit`。同时请求时复位后先选 a，受阻锁住来源，交付后另一端优先；空闲时两端 ready 跟随下游 | 1 位 |
| [broadcast](lib/trial/broadcast.xum) | `src → a, b`，无直通，两端各取一次。最后一端接收时可同沿换入；慢端阻止下一笔 | B+2 位 |

所有组件均有组合反压，连接时避免形成环。所有输入和输出都属于同一个时钟域，不能把同步复位组件直接接入异步断言、同步释放的域。

## 在音频监测中保留符号

[监测器](audio/monitor.xum)先给突发采样和参考值分别分配 FIFO 和槽，再合并、对齐，最后送到仪表与录音端。公开组件都接收 `T = sint[W]`，输出保留补码比较。需要支持基础字实参的开发版；`d45a5c3b` 只接受具名载荷。

```sh
d=experiments/stage126
target/release/xumi "$d/audio/monitor.xum" --library-root "$d/lib" --sim "$d/audio/short.jsonl"
```

第 6 拍沿后两端都能看到位型 128，表示 −128。第 7 拍只有录音端接受，仪表保持原项且 `negative=1`。第 8 拍仪表也接受后，输出 127，`negative=0`。

[原命令接法](dispatch/legacy/dispatch.xum)和[原监测接法](audio/legacy/monitor.xum)使用 `std.flow`、`std.queues`、[第 116 阶段流水](../stage116/pipeline.xum)和[第 96 阶段槽](../stage96/slot.xum)，可用相同的短向量比较。部分参数超出旧组件的验证声明，会有 `N_UNVERIFIED_PARAMS` 提示。

```sh
d=experiments/stage126
target/release/xumi "$d/dispatch/legacy/dispatch.xum" --library-root stdlib \
  --lib experiments/stage116/pipeline.xum --lib experiments/stage96/slot.xum \
  --sim "$d/dispatch/short.jsonl"
```

## 复测命令与仿真边界

开发机从仓库根运行，前三条需要 Python 3.11+、Yosys 0.52、Icarus Verilog 12.0 和 vvp。最后一条使用 Linux x86-64、Bubblewrap。Python 只在宿主机提供独立预期和核对产物。

```sh
xumi=target/release/xumi
python3 -m experiments.stage126 "$xumi"
python3 -m experiments.stage126.audio "$xumi"
python3 -m experiments.stage126.imaging "$xumi"
python3 -m experiments.stage126.standalone "$xumi"
```

- [派发](dispatch/traffic.py)分别给执行端和审计端记账。覆盖 FIFO 深度 1、2、3、5，流水 1～3 级，补码改到 65 位和新增一位告警。热请求与干净构建核对全部产物和轨迹，另验同宽错接、零深度、零级、缺库根、同型对调和撤回。
- [监测](audio/traffic.py)独立计算每路可接受量和竞争顺序。1、8 位均比较补码、无符号字和原接法，1 位还检查 `bit`。无符号和单比特变体在外端显式观测原符号位，不能用无符号小于零代替。
- [异步图像工程](imaging/README.md)只在异步存储口转换位串。时钟、释放和取消按事件日历验证。两个同步原件仅在重放各自已经释放的有效沿时使用。
- [隔离检查](standalone.py)仅挂载程序、基础运行库、Xumi 文件和短向量，验证四种输出、解释执行、拒绝和修正。使用静态 ORC 构建时加 `--static-orc`，不挂载系统库，额外重放 10 位和 129 位命令各 519 拍、70 位命令 523 拍、340 拍的监测及 19 个图像事件。129 位时 `W=124`，操作码和标签另占 5 位，按两端的独立队列检查高位。旧版 129 位拒绝用 `75f7ce8e` 的脚本和程序复现。

派发、监测与隔离检查默认使用冻结根 `lib` 中的 `trial.stream`。追加 `--library-root stdlib` 时改用正式 `std.stream`，旧对照仍读取原来的库键。各驱动输出每档状态与行为的实测值，综合命令和反压路径见[回放检查](replay.py)。
