# Xumi 标准库

使用当前主分支构建的 `xumi`，显式传入 `--library-root stdlib`。用 [`xumi catalog list --catalog stdlib/catalog.toml`](../docs/native-catalog.md) 列出公开接口，查询和编译都无需 Python。当前 7 个库键下有 40 个公开模块。需要在队列、仲裁或流水中保留数据类型时，先看 [`std.stream`](#传递带类型的数据)。

**库名和组件名统一用小写 `snake_case`。** 目录列出完整身份，如 `std.numeric.round_even`。在源码中先 `import std.numeric`，再写 `numeric.round_even`。开发版可直接写 `import std.bits` 和 `bits.mask_merge`，原来的 `as bit_ops` 别名仍然有效。新代码用 [`$uint_bits`](../docs/syntax.md#编译期运算) 计算无符号数所需位宽，用 [`$packed_width`](../docs/compile-time.md) 查询类型的打包宽度。从旧版升级请先看[改名表](#组件改名与迁移)。

## 传递带类型的数据

在调用者里定义载荷，整组连接 `data`、`valid` 和反向的 `ready`。下面的两级流水每级可独立暂停。给 `Reading` 增加字段不必同步更改两级的位宽或切片。

```xumi
import std.stream

module sensor(in clk: clock, in rst: bit, in pause: uint[2],
              sink src: Link, source dst: Link) {
    struct Reading { tag: uint[3], sample: sint[12] }
    interface Link { out data: Reading, out valid: bit, in ready: bit }
    sync rising(clk) reset high(rst) {
        inst path = stream.pipeline[T = Reading](clk = clk, rst = rst, stop = pause)
        connect src -> path.src
        connect path.dst -> dst
    }
}
```

`T` 必须显式给出，可传本地具名类型或 `bit`、`uint[W]`、`sint[W]`。以下 B 是一项的位数。按非复位上升沿前的 `valid & ready` 计交付，受阻时源保持载荷和有效。下表的五个组件用同步高复位沿取消未交付项，无效输出数据为零，组合反传就绪；增加流水级不会切断这条路径。

| 组件 | 交付与停顿 | 声明的状态位 |
| --- | --- | ---: |
| [stream.slot](std/stream/slot.xum) | 无直通，下一沿可交付，可同沿换入 | B+1 |
| [stream.fifo](std/stream/fifo.xum) | 深度 D 默认 3，须为正。无直通，满时可同沿出入，`used` 含队首 | D×B + `$uint_bits(D)` |
| [stream.pipeline](std/stream/pipeline.xum) | 级数 N 默认 2，须为正。无停顿延迟 N 拍。`stop` 第 i 位暂停第 i 级接收，首级为 0，不阻止已有效的数据交付 | N×(B+1) |
| [stream.merge](std/stream/merge.xum) | 两路直通轮询，复位后同时竞争先选 a，受阻锁定，交付后另一路优先 | 1 |
| [stream.broadcast](std/stream/broadcast.xum) | 无直通，a、b 分别确认，最后一份交付时可同沿换入 | B+2 |

`stream.fifo` 用寄存器而非 RAM。深队列若要保留具名载荷，选 [`stream.ram_fifo`](#选择时序切断和队列)；位串接口可选下方的 [`queues.fifo` 和 `queues.sync_fifo`](#选择流控组件)，只在存储边界打包。保留原来的位串接口时注意 `flow.stored` 空槽保留旧数据，`flow.broadcast` 则可配置接收端数量。见[迁移、逐拍验证与成本](../docs/stage-126.md)及[独立修改结果](../docs/stage-126-hold.md)。

### 按组传输与换钟

[双钟示例](../examples/std/transport.xum)每次把两条记录作为一组送入异步队列，另一端按原顺序拆开。组类型须声明为 `array Batch[N]: T`；只改数组名为 `Group`，即使形状不变，连接也报 `E_TYPE`。第 0 项最早到达，占最低 B 位。N 默认 2，任意正数都可以。不满一组不会自动交付或补零。

三项均为上升沿、共同高电平异步断言、按本域时钟同步释放（`reset async_sync high(rst)`）。复位立即取消在途项，包括半组。每域的前两沿用于释放，收集和拆分器在第三沿后开放接收。无效数据为零。

| 组件 | 交易与停顿 | 声明的状态位，不含共享复位链 |
| --- | --- | --- |
| [stream.gather](std/stream/gather.xum) | 接满 N 项后输出整组。交付整组的同沿可接受下一组首项，满时组合反传就绪 | N×B + `$uint_bits(N)` + 1 |
| [stream.scatter](std/stream/scatter.xum) | 收到整组后逐项交付，停顿保持当前项。最后一项交付的同沿可接下一组，组合反传就绪 | N×B + `$uint_bits(N - 1)` + 2 |
| [stream.crossing](std/stream/crossing.xum) | 在两个不同的时钟间传递 T。深度 D 默认 4，必须是至少 2 的二次幂。两端还须同步看到对端启动；腾出的空间和写入的数据要等指针同步后才可见 | D×B 位存储、8×`$uint_bits(D)` 位指针及同步级、4 位启动同步级 |

`crossing` 的 B 按实际传入的 T 计算，传整组时是整组的位数。它使用[异步 FIFO](../docs/storage.md#两个时钟如何交付)，不跨域组合反传就绪。仿真用 `--events` 同时给出两个时钟电平。器件实现还要检查同步链及布线偏斜。

### 选择时序切断和队列

[分组器](../examples/std/packetizer.xum)把有效掩码、尾标和一组输出字节保存在同一条 `Packet` 中。它在队列前用 [`stream.cut`](std/stream/cut.xum) 切断两个方向的组合路径。下面各模式均为上升沿、同步高复位；复位沿取消在途项。B 为每项位数，最短延迟按未停顿的传输拍数计。

| `cut` 的 MODE | 切断的组合路径 | 容量 / 最短延迟 | 声明的状态位 |
| --- | --- | --- | --- |
| 1 | 数据和有效位；就绪组合反传，满槽可同沿换入 | 1 / 1 | B+1 |
| 2 | 就绪；空槽直通，受阻时暂存 | 1 / 0 | B+1 |
| 3（默认） | 双向；满时弹出后下一拍才恢复接收 | 2 / 1 | 2×(B+1) |
| 4 | 不切断；无效数据仍归零 | 0 / 0 | 0 |

[`stream.ram_fifo`](std/stream/ram_fifo.xum) 使用深度 D（默认 16，正整数）的同步读 RAM。空时 `EMPTY=1`（默认）不直通，`2` 可直接交付。满时 `FULL=1`（默认）可同沿换入，`2` 必须等到下一拍；这两个选择独立。声明存储 D×B 位，读寄存器 B 位，两只指针各 `$uint_bits(D - 1)` 位，计数器 `used` 为 `$uint_bits(D)` 位。预取字已计入容量。复位清队列状态，不擦除 RAM。实际块数须查目标映射。

### 选取、分发与汇合

[检查点收集器](../examples/std/inspection.xum)演示同样的三条通道先按来源仲裁，再按目的地重排。调用者声明 `array Lanes[N]: T`，位 0 对应第 0 路。N 默认为 3，取任意正数。除纯组合的 `route` 外，按上升沿同步高复位。

| 组件 | 交付规则 | 声明的状态位 |
| --- | --- | ---: |
| [stream.arbitrate](std/stream/arbitrate.xum) | N 路轮转，从低位起，受阻锁定，源须保持请求和数据。`grant` 给出独热选择，只有同时就绪的选中路才交付。直通，无缓存 | N |
| [stream.group_arbiter](std/stream/group_arbiter.xum) | [成组轮转](../examples/std/group_mux.xum)。`last` 每路一位；只有选中项的 `final_item & dst.ready` 才换源。首项受阻、组中空拍或末项受阻时保留来源。直通，无缓存 | N+1 |
| [stream.route](std/stream/route.xum) | `index` 为 `$uint_bits(N - 1)` 位，只向一路交付。有效输入越界时 `miss=1` 并阻塞。受阻时连同编号一起保持 | 0 |
| [stream.join_many](std/stream/join_many.xum) | 各路独立接收一项，全部收齐后的下一沿起可整组交付。交付同沿各路可重新填入，不要求新组当拍齐备 | N×(B+1) |

需要保持同组顺序时用 `group_arbiter`；若每项都能换源，用 `arbitrate`。受阻输入须保持有效、数据和尾标。组内空拍时 `grant` 和输出有效位为零，其他路仍不能插入；没有尾标的组可无限阻塞，复位取消整组。各组最终结束且下游持续接收时，持续请求的一路至多等其他 N−1 组结束。

### 帧内换宽与乱序返回

- [stream.repack](std/stream/repack.xum) 每拍接收 A 项、输出 B 项（默认 2→3，均为正数）。声明 `array Input[A]: T` 和 `array Output[B]: T`，`keep` 每项一位；低位优先紧排选中项。无直通，组满或收到 `last` 后才能交付。无效尾项补零；未选中任何项的非尾拍被跳过，空帧尾仍产生 `valid=last=1, keep=0`。上一组交付后若剩余不足 B 项且已无待发尾标，可同时接收下一拍。用 `A+B-1` 个 T 寄存器、`$uint_bits(A+B-1)` 位计数和一位尾标。
- [stream.reorder](std/stream/reorder.xum) 在 `issue_valid & issue_ready` 时预留一个结果槽，标签从 0 循环分配。响应可乱序，只有尚未返回的有效标签才被接收，重复或非法响应置 `reject` 并丢弃。响应写入后最早下一拍按请求顺序交付，交付时才归还槽位，满时可同沿复用。`credits` 是可用槽数，`inflight` 只计未返回的请求。深度 D 默认 4，任意正数。每个槽存一项和两位标志，另有两个 `$uint_bits(D - 1)` 位指针和两个 `$uint_bits(D)` 位计数器。参见[三槽窗口](../examples/std/retirement.xum)。

两者均为上升沿、同步高复位。复位取消未交付的项；使用 `reorder` 时外部必须先丢弃已取消的旧响应，不能在标签复用后再返回。

## 按位宽选择组件

**位宽由调用方决定。** 满足结构条件的参数可以例化。在模块声明的验证范围外会收到 `NOTICE N_UNVERIFIED_PARAMS`，仍可编译、仿真和导出。下列范围对已知输入成立，时序模块从首次复位后使用。工具容量和目标后端限制仍适用。

| 组件 | 可例化条件 | 默认值 | 已声明的验证范围 |
| --- | --- | --- | --- |
| [std.flow.stored](std/stored.xum) | W 为正整数 | W=8 | W=1…16 |
| [std.flow.skid](std/skid.xum)、[cut_ready](std/cut_ready.xum) | W 为正整数 | W=8 | W=1、8、17 |
| [std.flow.broadcast](std/broadcast.xum) | N、W 均为正整数 | N=2，W=8 | (N,W) 为 (1,1)、(2,1)、(2,8)、(2,14)、(2,17)、(3,15)、(5,85) |
| [std.flow.join](std/join.xum) | A、B 均为正整数 | A=8，B=8 | (A,B) 为 (1,1)、(3,5)、(8,8)、(9,5)、(65,64) |
| [std.flow.merge](std/merge.xum) | W 为正整数 | W=8 | W=1、3、8、17、129 |
| [std.memory.multi_read](std/multi_read.xum) | R、W、D 均为正整数，POLICY=1 或 2 | R=2，W=8，D=4，POLICY=1 | [八组配置](std/multi_read.xum#L10-L17)涵盖 1～3 个读口，含两档 256×16 |
| [std.coding.pop_count](std/pop_count.xum)、[priority_encoder](std/priority_encoder.xum)、[std.numeric.magnitude](std/magnitude.xum) | W 为正整数 | W=8 | W=1…8、17、64、65、129 |
| [std.queues.fifo](std/fifo.xum)、[sync_fifo](std/sync_fifo.xum) | W、D 均为正整数 | W=8，D=3 | W=1 或 8，D=1…3；W=17，D=3 |
| [std.numeric.sum_tree](std/sum_tree.xum) | N、W 均为正整数 | N=3，W=4 | (N,W) 为 (1,1)、(2,3)、(3,4)、(4,1)、(5,7)、(9,8)、(3,65) |
| [std.numeric.sat_add](std/sat_add.xum) | W 为正整数 | W=8 | W=1…8、17、64、65、129 |
| [std.numeric.extend](std/extend.xum) | W 和 E 均为正整数，E 可以大于 W | W=8，E=3 | (W,E) 为 (8,3)、(16,3) |
| [std.numeric.narrow](std/narrow.xum) | 1 ≤ N ≤ W | W=9，N=8 | (W,N) 为 (9,8)、(13,8) |
| [std.numeric.round_even](std/round_even.xum) | 1 ≤ F < W | W=10，F=3 | (W,F) 为 (10,3)、(34,8) |
| [std.coding.mux](std/mux.xum) | N、W 均为正整数 | N=4，W=8 | (N,W) 为 (1,1)、(3,2)、(4,8)、(16,8)、(17,6) |
| [std.coding.one_hot_decode](std/one_hot_decode.xum) | N 为正整数 | N=8 | N=1、3、4、8、64、65 |
| [std.coding.binary_to_gray](std/binary_to_gray.xum)、[gray_to_binary](std/gray_to_binary.xum) | W 为正整数 | W=8 | W=1…8、17、64、65、129 |
| [std.bits.select_range](std/select_range.xum) | W、K 为正整数，1 ≤ N ≤ W | W=8，N=3，`K=$uint_bits(W−1)` | (W,N,K) 为 (8,3,3) |
| [std.bits.mask_merge](std/mask_merge.xum) | W 为正整数 | W=8 | W=8、32 |
| [std.queues.delay](std/delay.xum) | W、N 为正整数 | W=8，N=2 | (W,N) 为 (8,2) |

- `stored` 是上升沿单槽寄存器，W+1 位状态，同步高复位优先。无直通，最早下一沿交付，满槽可同拍替换。ready 组合反传，空槽保留末次载荷，使用时检查 valid。
- [额度例](../examples/std/quota.xum)先用 `numeric.sum_tree` 归约 `array Terms[N]: uint[W]`，再用 `numeric.sat_add` 限幅。两者都是纯组合电路，无状态。`total` 宽 W + ⌈log₂N⌉ 位，N−1 个加法节点、最多 ⌈log₂N⌉ 层，N=1 直通。`sat_add` 将两个 W 位无符号数全宽相加，严格超过 2^W−1 时才置 `clipped` 并把 `sum` 置为 W 位全一；保留溢出记录要由调用方另加寄存器。
- `extend` 同时给出补零和符号扩展，两个输出都是 W+E 位。纯组合接线，无复位或状态。
- `narrow` 同时提供低位、补码饱和结果和截限标志。N=W 时直通，标志为 0。N=1 时补码范围为 −1 和 0。普通窄化使用组合比较与选择，无状态。不能先截掉高位再判断是否越界。
- [round_even](../docs/stage-92-round.md) 把输入当成 W 位补码，除以 2 的 F 次方后取最近整数，恰好一半时取偶数。rounded 多留一位进位，宽 W−F+1。inexact 表示被舍位不全为零。纯组合加法和选择。需要饱和时按完整输出宽度另接 `narrow`。部分未知位可能使结果更保守。
- [mask_merge](../docs/stage-92-mask.md) 按掩码逐位选择，1 取 replacement，0 取 prior。changed 表示至少一位改变。纯组合选择与归约，无写入。未知掩码保留两侧相同的已知位。W≤64 按位选择，超出后使用向量逻辑。映射后的 LUT 和带写使能寄存器的仿真模型可能改变含未知位的行为。需要查未知来源时先看原始输出。
- [delay](../docs/stage-92-delay.md) 使用 N×(W+1) 位寄存器，上升沿同步高复位优先。advance=1 时全链前进，含本次输入沿在内第 N 个推进沿后可见，advance=0 时整链保持。空泡输出为零，会有组合屏蔽开销。没有 ready，末端未消费而继续前进会丢弃数据。按完整状态和中间节点宽度判断 ORC 适用性。

## 配对、轮询与独立读口

[告警记录器](../examples/std/README.md#两路告警配对与双读日志)把以下六个模块接在一起。流控和存储均为上升沿、同步高复位。复位沿不计交付，取消未交付项，不组合屏蔽沿前值。输入端在被接受之前须保持数据和有效信号。

- **两路各取一项**用 `flow.join`。A 在高位、B 在低位，两个独立槽占 A+B+2 位状态。较晚一端被接受后的下一沿最早交付。弹出同沿可换入。
- **两路选一路**用 `flow.merge`。空闲时两路 ready 跟随下游；同时有效时复位后先选 A，每次实际交付后另一端优先。受阻时锁住来源，`source_b` 指示是否选中 B。仅有 1 位状态、不存数据、无额外拍。两个流组件都组合反传 ready，不要构成环。见[停顿和面积代价](../docs/stage-117.md)。
- **计数、编号和幅度**均为零拍组合逻辑。`coding.pop_count` 返回 `$uint_bits(W)` 位计数，整棵树有 W−1 个加法节点。`coding.priority_encoder` 取最低置位，空集和编号 0 用 `valid` 区分。`numeric.magnitude` 同时输出符号和 W 位无符号幅度，可表示最小负数的绝对值。见[未知位与树深对照](../docs/stage-122.md)。
- **同拍读 R 个地址**用 `memory.multi_read`。一个掩码写口，R 份 W×D 存储，低位为读口 0，各路下一拍读出，关闭读使能时保持。POLICY=1 同址读旧，2 按掩码旁路读新并增加寄存器。越界读零、越界写忽略。复位清读出、阻止新写，不清表。不要读尚未写入的位后假定为零。见[双口示例](../experiments/stage119/read_pair.xum)与[真实 RAM 复制成本](../docs/stage-119.md)。

## 将同一笔数据交付给多个接收端

导入 `std.flow`，例化 `flow.broadcast[N = 2, W = 8]`。一个 W 位词配 N 个待确认位。每路独立握手，第 i 路占 `data_out` 从 i×W 起的 W 位，无效时读零。第 0 路占最低位。接收端已经取走的副本不会再出现，慢端会阻止下一词进入。

上升沿同步高复位，复位沿取消所有待交付副本，不组合屏蔽沿前输出。无直通，最早下一沿交付。最后一个接收端取走旧词的同沿可接收新词；`ready_out` 到 `ready_in` 是组合路径，不能接成环。要求立即屏蔽时注意[额外归零逻辑](../docs/stage-108-hold.md)。

## 转换格雷码

导入 `std.coding`。`coding.binary_to_gray[W = W](binary = word)` 的输出是 `gray`，`coding.gray_to_binary[W = W](gray = code)` 的输出是 `binary`。两者均为 W 位纯组合电路，W=1 时直通，无状态和额外周期。编码用 W−1 次异或，解码按跨度倍增的前缀树展开，8 位时用 17 个异或、3 级。与串行链相比，前缀树可以用更多逻辑换取更短的路径。详见[硬件对照](../docs/stage-110.md)。

这两个模块都不是跨时钟域同步器。[位置读出例](../examples/std/position_log.xum)在同一时钟域内解码、修正位置、分给两个接收端，再为其中一端编码。

## 按编号选择一路

`import std.coding` 后用 `coding.mux[N = 3, W = 2](words = word, index = i)` 选择三路两位数据，最低两位为第零路。需要同一编号的独热使能时用 `coding.one_hot_decode[N = 3](index = i)`。两者都是组合逻辑，输入下标宽度 `$uint_bits(N - 1)`，即使 N=1 也至少一位。拒绝无效请求时看 `valid`，不要靠数据是否全零猜测。

对三路输入，编号 0、1、2 分别产生 001、010、100。编号 3 无效，`data_out` 和 `one_hot` 都为零。编号为 0X 时一定有效，1X 则有效性未知。见[完整接线](../experiments/stage103/delivery/examples/std/readout.xum)与[选择树成本](../docs/stage-97-components.md)。

## 从一字中读出动态位段

`bit_ops.select_range` 从 `offset` 向高位取连续 N 位。最低位编号 0。纯组合，无额外状态或写回。若窗口越过最高位，整个结果为零且 `valid=0`。合法的全零数据仍有 `valid=1`。部分未知下标可能使数据保守地变为未知。需要单个 bit 时取 `bit_at(field.value, 0)`，同时检查有效位。静态下标直接用 `bit_at` 或 `slice`。

```xumi
import std.bits as bit_ops

module field_read(in word: uint[13], in start: uint[4], out code: uint[3], out ok: bit) {
    inst field = bit_ops.select_range[W = 13, N = 3, K = 4](data = word, offset = start)
    drive code = field.value
    drive ok = field.valid
}
```

## 选择流控组件

按上升沿前的 valid 和 ready 同时为真登记一次传输。同步高复位沿清空队列，取消在途项，不计交付。下列组件的无效输出载荷为零。见[三种槽的同输入对照](../experiments/stage93/flow/compare_slots.xum)、[四级连接](../experiments/stage93/flow/edit/usinglib/first.xum)和[逐拍对照](../experiments/stage93/flow/README.md)。

| 需求 | 选择 | 时序与代价 |
| --- | --- | --- |
| 同一词由 N 路分别确认 | `flow.broadcast` | 一槽，W+N 位状态。慢端会阻塞下次换入 |
| 空时当拍交付，阻塞才暂存 | `flow.skid` | 一槽，W+1 位状态，数据和 valid 有直通路径 |
| 前向、反向都切断组合路径 | `flow.cut_ready` | 两槽，2×(W+1) 位状态。与 skid 一样，满时弹出要到下一拍才接受新项 |
| 满时也能同拍换入 | `queues.fifo` | D 槽，空时不直通。深度 2 用两组寄存器，其余用组合读 RAM、双指针和计数器 |
| 需要同步读口 | `queues.sync_fifo` | D 槽，预取计入容量，读写同址取新值。同步读输出与指针需要状态，浅队列可能更贵 |

两个队列都组合反传 ready，输出 `used: uint[$uint_bits(D)]`。同步读不保证综合为块 RAM。仅需一槽、无需直通且需要满槽换入时用 `flow.stored`。

## 编译示例

用[完整调用例](../experiments/stage91/widths/Limit.xum)把 26 位输入限到 8 位。标准输出只含 Verilog，提示发往标准错误。

```sh
cargo build --locked --release --bin xumi
target/release/xumi experiments/stage91/widths/Limit.xum --library-root stdlib -P W=26 -P N=8 --emit v
```

[组合例](../examples/std/Blend.xum)把舍入、逐位合并和两级延迟串起来。第 3 拍暂停时组合结果已是 162。第 4、5 拍沿后依次输出 160、162，第 6 拍沿后为空泡。

```sh
target/release/xumi examples/std/Blend.xum --library-root stdlib --sim examples/std/blend.jsonl
```

## 组件改名与迁移

开发版的库键保持不变，库声明、组件和实现文件统一小写。下表为源码不兼容改动，旧名没有别名。端口、形参、默认值和电路行为与改名前的开发版一致。

| 库键 | 原声明 → 新声明 | 原组件 → 新组件 |
| --- | --- | --- |
| `std.flow` | `Flow` → `flow` | `XStored` → `stored` |
| `std.numeric` | `Numeric` → `numeric` | `XExtend` → `extend`、`XNarrow` → `narrow`、`XRoundEven` → `round_even` |
| `std.bits` | `Bits` → `bit_ops` | `XMaskMerge` → `mask_merge` |
| `std.queues` | `Queues` → `queues` | `XDelay` → `delay` |

1. 保留 `--library-root stdlib`。按表修改实例引用，逻辑导入的局部简称可自行选择。用相对路径导入时同步更新库声明名。直接引用实现文件时换成同名小写文件，如 `stdlib/std/narrow.xum`。
2. 检查 `--emit sources` 和 `--emit signature`。更新外部 RTL 对模块名的引用、测试台和映射文件。使用工程锁时先复核依赖，再用 `project --write-lock` 更新并用 `--locked` 验证。回退时一起恢复调用方、编译器、库根和锁。
3. [1.0.1 发行包](../docs/1.0.1.md)只有旧名 `XStored`、`XExtend`、`XNarrow`，接受对应的 20 组验证点。升级要同时更新编译器以支持[验证属性](../docs/stage-91-parameters.md)。沿用 1.0.0 默认值的工程请显式传入 `extend` 的 E=8 和 `narrow` 的 W=10。

[实验目录](../experiments/stdlib/README.md)保留历史接口供重放。不要叠加有重复键的目录。旧版的[组合与升级记录](../docs/stage-92-integration.md)使用当时的库和模块名。
