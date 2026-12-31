# 第 97 阶段　按实际任务选用通用组件

需要保留时序状态的五种新组件放在[显式试用根](../experiments/stage97/additions/)中。交叉选择、加法树、可停顿流水、比较、饱和与复位释放直接使用已有机制。下表每行都对应可执行的普通 Xumi 调用者。

| 要完成的操作 | 可直接试用的路径 | 选择前先确认 |
| --- | --- | --- |
| 变宽或串并转换 | [trial.streams.gearbox](stage-97-additions-gear.md) | 同钟，低位先行，帧尾标明有效位数。9,125 拍，65→9 的反压路径由 13 级减至 3 级 |
| 从多个有效输入选一个 | [demo.service.arbitrate](#多路事件如何选择) | 固定优先或轮询。只记授权状态，未被消费的输入由发送者保持 |
| 多路成组并逐路确认 | [trial.distribution.rendezvous 和 broadcast](stage-97-additions-scatter.md) | 不齐不能出组，最后一个消费者决定何时腾出广播槽。1,155 拍，两路版成本与已有二路组件相同 |
| 多选、求和、比较、限幅并带背压输出 | [window_sum 组合例](#多选后的比较限幅与流水) | 选择未命中不能混同于读到零。先保留全宽差值，再用正式库 `std.numeric.narrow` |
| 两个端口分别读写小表，同步释放 | [trial.tables.dual_rw 和原生 async_sync](stage-97-additions-dual.md) | 同址读旧值，双写冲突时 B 须重试。1,638 个数字事件。需硬 RAM 且只需一读一写时优先用原生 RAM |

所有试用组件都需显式指定各自的 `--library-root`。已登记最小行为、反例和公开调用，尚无这五个接口各自的两种独立领域、封存工程与配对修改完整证据，保留在实验目录。通用综合只比较逻辑代价。变宽组件的注错版有一项[复位前的已知位差异](stage-97-additions-gear.md#验证和取舍)。

## 多路事件如何选择

```sh
d=experiments/stage97/additions/routing
target/release/xumi "$d/collector.xum" --library-root "$d/lib" --sim "$d/collector.jsonl"
target/release/xumi "$d/collector.xum" --library-root "$d/lib" -P N=9 -P W=17 -P P=1 --emit sv
```

[collector](../experiments/stage97/additions/routing/collector.xum) 将位 i 的请求与从 i×W 开始的 W 位数据对应。例子中第 4 路先到，阻塞时第 0 路到达。第 4 拍沿前 `taken=16`，本次只消费数据 5。沿后已能看到下一位获准者的数据 1，到第 5 拍才交付。

[arbitrate](../experiments/stage97/additions/routing/lib/demo/arbitrate.xum) 要求 N 为正。P=1 时编号小者优先，持续请求可能使高编号输入饥饿。P=2 时复位后从 0 开始，只有交付才轮转。无请求时授权、确认和调用者的数据均为零。停顿时保持所选来源，上游在收到 `taken` 前须保持请求和数据。没有额外数据寄存器。上游停止提交且下游持续接收时，至多 N 个在线上升沿可排空各路当前项。

**系统在复位期间须拉低 `online`。** 初稿把同步复位当作数据屏蔽授权，被 `E_RESET` 拒绝。改为用独立的 `online` 表示允许交易，非复位时拉低它只暂停交易并保留仲裁状态。复位沿优先清除状态，各发送端同时取消未完成项。试过在静态分支内声明寄存器，`E_SYNTAX` 拒绝。最终统一声明 N 位偏好掩码，用全零表示可选任一路，最低位恒零。综合后只需 N−1 个触发器。

[初版](measurements/stage-97/additions/routing-initial.json) `5dd97b62` 用两次减法取得最低独热位及停顿掩码，每路载荷分别屏蔽再作或。[改进版](measurements/stage-97/additions/routing.json) `92cc8033` 对请求向量 x 只计算一次补码负值。x 与负值相与隔离最低置位，异或产生所有更高位的掩码，交付后可直接用于轮询。调用者按独热授权串接选择器。以下组合单元不含触发器，深度为最长组合级数。两种 RTL 与字级 RTLIL 计数相同。

| N×W，轮询 | 触发器 初版→当前 | 组合单元 初版→当前 | 深度 初版→当前 | 当前门级 RTLIL 组合单元 / 深度 |
| --- | ---: | ---: | ---: | ---: |
| 1×1 | 1→0 | 8→4 | 4→2 | 4 / 2 |
| 2×8 | 2→1 | 45→34 | 10→8 | 34 / 8 |
| 3×8 | 3→2 | 76→56 | 12→10 | 56 / 10 |
| 5×8 | 5→4 | 140→101 | 16→12 | 100 / 14 |
| 9×17 | 9→8 | 423→273 | 20→17 | 269 / 19 |

固定优先和轮询的当前计数相同。若只需要两路轮询，沿用[二路比较例](../experiments/stage97/additions/routing/pair.xum)更省。该例把原始 ready 信号换算成确认脉冲，空载屏蔽数据，在同样的 258 拍及引脚下使用 1 个触发器、30 个组合单元和 7 级深度。多路调用的价值在于变更 N 不用改接线。

## 多选后的比较、限幅与流水

```sh
d=experiments/stage97/additions/routing
s=experiments/stage96
target/release/xumi "$d/window_sum.xum" --library-root stdlib \
  --lib "$s/crossbar.xum" --lib "$s/sum_tree.xum" --lib "$s/pipeline.xum" \
  --lib "$s/slot.xum" --sim "$d/window_sum.jsonl"
```

[调用例](../experiments/stage97/additions/routing/window_sum.xum)由 [96 的三个参数化结构](../experiments/stage96/README.md) 和 [narrow](../stdlib/std/narrow.xum) 组成。第一次用三个索引同时选择第 0 项，和为 3×63=189，输出限幅到 127。第二次三路都读到零，`hits=7`。第三次索引都越界，`hits=0`。无命中时和也是零，减门限 200 后限到 −128，8 位编码为 128。结果依次在第 6、7、8 个上升沿交付。

M 个 W 位无符号数求和，保留 B=W+bits(M−1) 位。门限同宽，用无符号 `sum.total < target` 检查是否低于门限。两侧先补一位零再相减，B+1 位补码差不会溢出。Q 取 1 至 B+1，Q=1 时只能表示 −1 或 0。将命中位、比较、限幅标志和结果合为一个令牌，S 个槽共声明 S×(M+Q+3) 位状态。每个槽的 `stop` 仅阻止新项进入本级。同步高复位或 `flush` 取消在途项。停止送入、清除停顿且末端持续接收时，至多 S 个上升沿排空。

用[手写正负界限比较](../experiments/stage97/additions/routing/explicit.xum.in)替换标准库实例，其他输入、观测点和流水均不变。表中每格为触发器 / 组合单元 / 最长组合级数。部分常量或重复信号综合后不再单独保存，不能按输出位数推断物理状态量。

| N×M，W/Q/S | 手写，双 RTL 和字级 | narrow，双 RTL 和字级 | 手写，门级 | narrow，门级 |
| --- | ---: | ---: | ---: | ---: |
| 1×1，1/1/1 | 5 / 34 / 11 | 4 / 30 / 9 | 5 / 38 / 11 | 5 / 34 / 9 |
| 5×3，6/8/3 | 42 / 349 / 37 | 42 / 332 / 27 | 42 / 334 / 30 | 42 / 298 / 25 |
| 3×5，9/8/5 | 80 / 616 / 46 | 80 / 594 / 39 | 80 / 538 / 33 | 80 / 501 / 31 |
| 4×4，7/10/2 | 27 / 380 / 37 | 23 / 352 / 30 | 27 / 357 / 29 | 25 / 303 / 24 |

## 两组调用的复测依据

[预登记](../experiments/stage97/additions/routing/README.md) `e4ad35bc` 后用[独立预期](../experiments/stage97/additions/routing/__init__.py)核对沿前和沿后，首次复位前不计。解释器与四种输出综合前后均通过。五档仲裁各两种策略共 2,600 拍，1,446 次交付，421 个阻塞拍，另跑旧二路对照。全请求时连续观察 4N 次成功交付，轮询按序各获 4 次，固定优先只选第 0 路。四档数据路径每版 1,062 拍，494 项接受，464 项交付，复位取消 16 项，清除取消 14 项。重复对照算入运行量后共 19 组、4,982 拍。

五项[注错](../experiments/stage97/additions/routing/__main__.py)在解释器和四种输出综合前后均命中同一首差。停顿仍轮转在第 3 拍沿前将 `winner` 从 16 改为 1。反转来源在第 2 拍沿前将 `payload` 从 155 改为 0。漏限幅与漏尾项都在第 4 拍沿后首次暴露，分别是 `delta` 得到 189 而非 127、`clipped` 得到 0 而非 1。忽略停顿在第 12 拍沿前误报有空位。缺少实验库根、N=0、P=3 分别报 `E_IMPORT`、`E_PARAM`、`E_CONSTRAINT`。N=6 可以生成 Verilog 并给出覆盖范围提示。

复测用默认 Rust 构建、Python 3.11+、Icarus 12.0 与 Yosys 0.52。通用硬件用 `synth -flatten -noabc`，不推断特定器件频率。第一个命令离线核对归档，第二个运行上述两组调用，其他三组见各自报告。

```sh
python3 -m unittest discover -s experiments/stage97/additions -t .
python3 -m experiments.stage97.additions.routing --compiler target/release/xumi --json target/routing.json
```
