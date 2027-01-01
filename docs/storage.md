# 第三阶段验收记录 · RAM、有限队列与跨时钟交付

**开发版用同一个 `xumi` 编译、回放和检查存储结构。** 从[镜像与仿真](#rust-存储与镜像)开始，按[读写端口与冲突](#ram-端口与冲突)选择同址行为。用[类型化存储与独立读写时钟](stage-132.md)保留记录及采样域，用[独立合同](stage-132-contract.md)核对端口意图。原始单钟与跨域验收分别见 [8b](stage-8b.md) 和 [8c](stage-8c.md)。

多个读写者需要混宽访问时，用 `xumi memory generate PLAN.toml --out DIR` 在新目录生成普通模块和合同。复查时追加 `--check`。能重试优先选轮转；并行写要承担额外的副本和归属表，重叠掩码仍须重试。见[可运行配置与成本](stage-138.md)。需要[单个双写硬宏](stage-138-macro.md)时显式选择目标包，生成器不自动替换存储。

[同步 FIFO](../examples/storage/fifo.xum)直接用普通寄存器方程和 RAM 写成，深度取实际容量。跨域原语把时钟、复位和握手两端保留在硬件 IR 中。

| 需求 | 可运行示例 | 接口保证 |
| --- | --- | --- |
| 同域随机访问 | [Ram](../examples/storage/ram.xum) | 一读一写，读延迟与同址冲突显式选择，可按位写入 |
| 独立读写时钟 | [按字节写、按双字节读](../experiments/stage132/dual_capture.xum) | 每端独立复位，读延迟一个读沿。工程必须保证无同址碰撞 |
| 同域顺序传输 | [Fifo](../examples/storage/fifo.xum) | 任意正深度，满时可同时出入，空时无旁路 |
| 跨域观察稳定电平 | [LevelBridge](../examples/clocks/level.xum) | 两级同步，允许漏掉短脉冲 |
| 跨域交付事件 | [EventBridge](../examples/storage/event.xum) | 无载荷，一次最多一件在途，消费后返回确认 |
| 跨域按序交付数据 | [AsyncFifo](../examples/storage/async_fifo.xum) | 带载荷，深度为至少 2 的二次幂，两端允许停顿 |

## 复现

从仓库根运行。第二条的两个时钟各控制一个端口。`xumi memory` 给出实例路径、声明容量、读写域、读延迟、掩码与共享写总线。它不推断实际硬块数。

```sh
xumi examples/storage/fifo.xum -P D=5 -P W=17 --emit sv
xumi memory experiments/stage132/dual_capture.xum
xumi memory experiments/stage132/score/score.xum --check experiments/stage132/score/ports.json
xumi experiments/stage132/dual_capture.xum --events experiments/stage132/dual_capture.jsonl
xumi examples/storage/async_fifo.xum -P D=8 --emit ir
```

第三条将 `0xAB`、`0xCD` 分两拍写入第 17 行的低、高字节。第 8 个事件同时触发读写沿，但写掩码为零，读到 `0xCDAB`（52,651）。把最后一条改为 `-P D=3` 会在通道声明处收到 `E_CHANNEL`。同深度的同步 FIFO 可以使用。`W` 是字宽，`D` 是字数。具名域、复位与沿的含义见[时钟规则](clocking.md)。

## Rust 存储与镜像

工程模式可用 [清单和锁绑定镜像](stage-31b.md)，包含本节 ROM 的完整示例。

用 `cargo build --release --locked` 构建后，从仓库根运行[三字 ROM](../examples/storage/rom.xum)。同一时钟电平下，改变地址就能读到新值。五个事件依次得到 10、165、255、0、165，地址 3 已越界。

```sh
target/release/xumi examples/storage/rom.xum --image CODE=examples/storage/rom.hex \
  --events examples/storage/rom.jsonl --known-bits
target/release/xumi examples/storage/rom.xum --image CODE=examples/storage/rom.hex --emit ir
target/release/xumi examples/storage/ram.xum -P D=3 --emit sv
target/release/xumi examples/storage/fifo.xum -P D=3 --emit rtlil
```

```text
rom table: uint[8] depth 3 init CODE
port value = read_now(table, addr)
```

- 沿用下节的端口规则。`rom` 必须绑定镜像，恰好一读、禁止写。`ram` 可追加 `init DATA`，仍须一读一写。`rom` 和 `init` 只在声明的相应位置有特殊含义。文件路径属于构建输入。多个镜像分别传 `--image 名称=路径`，同一镜像可由多处声明引用。
- [镜像](../examples/storage/rom.hex)是 UTF-8 文本，从地址 0 顺序排列，每个非空数据行写一个无符号十六进制字，允许空白和 `//` 注释。不可用 `0x`、下划线、未知数字或稀疏地址。字数必须等于深度，值必须装得进字宽。错误定位到文件行和 `init` 引用。缺少绑定时直接定位到引用。
- 每个实例从镜像取得自己的初值。无镜像 RAM 上电未知，显式全零镜像上电全已知。复位阻止写入、清同步读结果、保留数组。组合读仍取当前地址。各域可独立选择上升沿或下降沿、同步复位或无复位。无复位使用 `domain d = falling(clk) reset none`、数据口标 `@d`、主体写 `sync d`。
- [R8](stage-r8.md) 扩展了 Rust 的 `read_now`，允许所在单沿域采用 `async_sync`。有写口时，外部复位断言与本域释放链任一有效都会禁止写入，包括断言与写沿同一事件。外部撤销后的前两个有效沿仍不写，第三沿才能写。组合 ROM 单独使用时不产生释放链，也不要求先断言复位。双沿存储、直接异步复位存储及 `async_sync` 下的注册读均报 `E_RAM`。
- 观察未知位用 `--events --known-bits`。上例首个 `after` 是 `{"q":{"known":255,"value":10}}`。`known` 的 1 表示已知，未知位置的 `value` 固定填零。`expect` 仍用整口数值或 `null`，后者表示至少一位未知。`--sim` 需要首拍同步复位并拒绝可见未知位。带 LLVM 的构建可显式加 `--engine orc`，支持[超宽存储字](stage-143.md)。对照[部分写及可见未知位](stage-141-hold.md)与[物理上电行为](stage-190-storage.md#描述和代价)。

[8b 验收](stage-8b.md)记录缓存、层次仿真、四种输出和容量边界。第三阶段原始实验使用 Python。Rust 已支持下文的事件桥、异步 FIFO 和多时钟层次，见 [8c 复测](stage-8c.md#复测结果)。

[原生回放 `xumi replay writes`](stage-135-replay.md#从接受验证到实际写沿) 比较逻辑接受和实际写入，支持整字及掩码片段。[早期跨映射实测](stage-68.md)记录了当时使用的 Python 接口。复位前接受的写入可能到下一沿才在硬块生效。用例同时核对分配的物理引脚和可见读值。延迟来自具体映射，不能由物理写入拍数改变 Xumi 的端口合同。

## RAM 端口与冲突

在单一上升沿或下降沿的 `sync` 块内，寄存器与电平同步器之后声明 RAM。`port` 可和 `let`、`inst` 交错，引用须先定义。`write` 位于这些绑定之后、状态方程之前。每条 `ram` 声明恰好一个读端口和一个写端口。写口必须在声明域，只有 `read_disjoint` 允许另选读域。缺失或重复端口、双沿存储和零深度报 `E_RAM`。

```text
ram cells: uint[W] depth D
port result = read_old(cells, raddr, re)
write cells(waddr, wdata, we, mask)
drive q = result
```

地址类型为 `uint[$uint_bits(D - 1)]`，深度 1 仍有一位地址。读写使能为 `bit`。`ram` 和 `rom` 的字可为 `bit`、`uint`、`sint`、本模块记录、枚举、数组或显式绑定的类型形参。写数据与读口保留声明类型。可选掩码始终为 `uint[字宽]`，即使[数据为 `bit`](../experiments/stage132/flags.xum) 也用 `uint[1]`。写使能为 1 时在有效沿提交，掩码中的 1 覆盖相应位，其余位保留。省略掩码即整字写。已知地址越界时忽略写入，实际发起的读返回零。

| 读表达式 | 延迟 | 同址且读写均有效时 |
| --- | ---: | --- |
| `read_old(cells, raddr, re)` | 1 拍 | 在有效沿采样写入前的字 |
| `read_new(cells, raddr, re)` | 1 拍 | 在有效沿采样掩码合并后的字，未写位沿用旧值 |
| `read_disjoint(cells, raddr, re)` | 1 个读沿 | 禁止同一事件内有效读与实际写命中同一字；不提供旁路或仲裁 |
| `read_now(cells, raddr)` | 0 拍 | 组合读，沿前可见旧值，沿后可见更新值 |

三种同步读在 `re=0` 时保持输出。复位优先：读域复位清零读寄存器，写域复位禁止写入。`read_now` 没有使能和输出寄存器，复位期间仍能读数组。**复位保留数组内容。** 未写过的位在四态 RTL 仿真里保持未知，软件不能假设它们为零。当前验收的地址、掩码与控制输入取确定值，未定义完整的 X/Z 传播规则。

**按类型存储，按位掩码。** 下例把一位有效标记和七位补码保存在同一个字。低四位可以独立更新，输出仍为 `Item`，不是 `uint[8]`。

```xumi
module table(in clk: clock, in rst: bit, in we: bit, in d: Item,
             in mask: uint[8], out q: Item) {
    struct Item { valid: bit, sample: sint[7] }
    sync rising(clk) reset high(rst) {
        ram rows: Item depth 2
        port word = read_new(rows, 0, 1)
        write rows(0, d, we, mask)
        drive q = word
    }
}
```

保存为 `table.xum`。先整字写 `0xA5`，再用掩码 `0x0F` 写 `0x3C`。第二次同址读取，`read_new` 得到 `0xAC`，保留原有效位与高三位数据。若用 `read_old`，两次读取将依次得到未初始化值和 `0xA5`，用 `--events` 观察。

```sh
xumi table.xum --sim - <<'JSON'
{"inputs":{"rst":1,"we":0,"d":0,"mask":0},"expect":{"q":0}}
{"inputs":{"rst":0,"we":1,"d":165,"mask":255},"expect":{"q":165}}
{"inputs":{"rst":0,"we":1,"d":60,"mask":15},"expect":{"q":172}}
JSON
```

**独立读写时钟。** 在写域声明 RAM 和写口，在读域写 `port word = read_disjoint(rows, addr, re)`。两个域都要求单沿、同步复位或无复位，也可使用同一个域。若同一事件内读写沿都有效、同址且至少写入一位，解释器在提交前报 `E_RAM_COLLISION`。关读、关写、全零掩码或任一端复位时不触发冲突。该规则不检查物理时钟之间的最小间隔；跨域读写仍需由工程协议保证地址所有权及器件要求的安全窗口。

**位宽和端口数。** [双钟采集器](../experiments/stage132/dual_capture.xum)利用掩码只写一条字节通道，读取完整字；[系数表](../experiments/stage132/coefficients.xum)一次写一对系数，读端仅在发起读时锁存奇偶选择位。需要多个并发写者时显式组织分银行、复制或仲裁，见[同拍双写与轮转仲裁的代价](../experiments/stage132/physical/README.md)。轮转只接受一笔，未获准的写者必须保留请求。

**实现选择。** 用 [`xumi memory select`](stage-149.md) 按端口和负载比较实现，再显式选定、验锁。声明 RAM 位数相同不保证物理块数相同。传具名流时还可用 [`std.stream.ram_fifo`](stage-148-queue.md)，按需要选择空队直通和满队替换。

**目标映射**　相同延迟与读值可能对应不同硬件。整字、无写掩码的 `read_new` 在深度 255 和 256 的独立端口对照中，双 RTL 和字级 RTLIL 均恢复[同步块 RAM 推断](stage-148-ram-mapping.md)。在 [iCE40 对照](stage-36c.md)里，带逐位掩码的 `read_new` 默认双 RTL 展开为触发器。项目可[显式旁路](stage-36a.md)，或按[试验构建](stage-36d.md#复跑)选择 `experimental-ram-forwarding`。该开关只改带掩码的同步读新值双 RTL，新增 2W+1 位寄存器与沿后组合逻辑，默认关闭。实际容量和时序需复核目标映射。初值验证见 [HX1K 位流](stage-36a.md)与 [ECP5 调色板](stage-36b.md)。

另一个默认关闭的 [`experimental-rtlil-forwarding`](stage-39a.md) 只影响 `--emit rtlil` 的整字与掩码 `read_new`。它寄存旧字、同址标志、写数据、逐位使能、读使能和上次读值，原始读口寄存器由 W 位变为 4W+2 位。在关读时也采样旧字，最终保持上一次的可见值。延迟仍为原同步读延迟，沿后增加组合逻辑。[四态重放](stage-39four.md)说明最后一次选择的重要性。两开关可独立构建，均不改变直接门级展开。启用前应在目标和调用者上复查[资源、下游路径和编辑代价](stage-40.md)。

## 同步 FIFO

非复位有效沿前，`valid_in & ready_in` 接收一项，`valid_out & ready_out` 交付旧队首。发送者在阻塞期间保持有效位和载荷。沿后核对新队首与 `used`。空时 `valid_out=0` 且数据为零，首次写入要到下一有效沿才能交付。同步复位沿不计交易，沿后占用数和指针清零，旧数据由有效位隔离。

`used` 的位宽为 `bits(D)`，地址宽度为 `bits(D - 1)`。头尾到 `D - 1` 后显式回到 0。例如深度 3 的地址有两位，地址 3 永不使用。满时 `ready_in` 取决于 `ready_out`，由此引入一条反向组合路径。下表假设深度 1，队首原为 A。

| 沿前输入 | 当沿交付 | 沿后队首 | 沿后占用 |
| --- | --- | --- | ---: |
| 提供 B，接收端阻塞 | 无 | A | 1 |
| 继续提供 B，接收端就绪 | A | B | 1 |
| 无输入，接收端就绪 | B | 无 | 0 |

这个例子中读写地址始终相同。只检查沿后队首会漏掉实际交付错误。[独立队列模型](../experiments/syntax/check_fifo.py)用 Python `deque` 按容量接收和交付，不复用 RTL 指针算法。测试包括空读、满后阻塞 16 拍、持续尝试溢出、连续同时出入超过四倍深度、随机反压、中途复位及排空。

## 两个时钟如何交付

发送整条记录时，写 [`channel link: async_fifo[Item, 4] from src to dst`](stage-137-cdc.md)，源端 `send link(valid, item)`，接收端直接读取 `link.data` 的字段。两端按有效沿前的握手计数，复位取消未交付项。已经使用握手接口的工程可以直接用 [`std.stream.crossing`](stage-140-stream.md)；需要同时改变每拍传输的项数时，参见[成组收发示例](../examples/std/transport.xum)。

Rust 可直接编译原事件桥和异步 FIFO 示例。用 `--events` 指定所有时钟电平，必要时加 `--known-bits`。同一行内的多个有效沿都读取本次更新前的值。多时钟设计不用隐式单沿；显式事件可选 `--engine orc`。[Relay](../examples/stage8c/Relay.xum) 展示如何让生产者、队列与消费者共享顶层各自域的复位释放链。完整命令见[多时钟复测](../experiments/stage8c/README.md)。

通道写在具名域声明之后、各 `sync` 块之前。下例摘自[异步 FIFO](../examples/storage/async_fifo.xum)。两个端点各写一次，`send` 与 `accept` 放在本域局部绑定和存储写端口之后、`next` 和 `drive` 之前。

```text
domain src = rising(clk_src) reset async_sync low(rst_n)
domain dst = falling(clk_dst) reset async_sync low(rst_n)
channel link: async_fifo[W, D] from src to dst

sync src {
    send link(valid_in, data_in)
    drive ready_in = link.ready
}
sync dst {
    accept link(ready_out)
    drive valid_out = link.valid
    drive data_out = link.data
}
```

源端只读 `link.ready`，目的端读 `link.valid` 和 `link.data`。跨域直接读数据、把外域信号用于接收使能、在错误域绑定端点均报 `E_CDC`。两个端点需要不同的时钟输入、同一外部异步复位和相同极性。独立复位、同一时钟的两个相位以及单侧复位后的重放不在本轮协议内。

- **启动与中断**　共同复位异步断言，立即关闭两端并丢弃全部在途项。每域用两个本地有效沿释放，再用两级同步观察对端已释放。未启动的对端不能被当作就绪。每个域共享一条本地释放链。启动后某一端停钟，另一端仍可在已知的空位或有效数据范围内前进。
- **事件桥**　写成 `channel link: event_bridge from src to dst`，源端用 `send link(valid_in)`，目的端去掉数据输出。源端握手翻转请求位，目的端两级同步后在请求与确认不同期间保持有效。只有目的端握手才更新确认。源端再过两级看到确认才可接收下一件。忙时发出且不保持到握手的短脉冲没有交付保证。
- **异步 FIFO**　写端在源沿写数组，目的端组合读队首，无效时数据为零。两侧各保存本地二进制指针和同拍寄存的格雷码。地址外多一位表示回绕。跨域只同步对端寄存的格雷指针和启动状态，数据在队列槽位中保存。读指针等于同步后的写指针时判空。写指针等于同步后读指针翻转最高两位的值时判满。因为二进制相差一圈只翻转最高位，`g = b ^ (b >> 1)` 的最高两位同时翻转。深度 2 也适用。
- **验收条件**　在两次复位之间，若时钟持续推进并且接收端最终消费，所有已接受项应按顺序恰好交付一次。两侧观察对端进度有滞后，满后腾出槽位需要等待同步，不能假定两侧瞬时占用数相等。

[双钟测试台](../experiments/syntax/check_channels.py)先在两个有效沿之前采样握手，再一起推进同时触发的时钟。每次重新启动清空参考队列。检查停钟时复位、打断释放、对端未启动、两级往返、恰好填满、阻塞 32 次、停写排空和错误边沿。连续流的源周期、目的周期、目的相位依次取 `(2,5,0)`、`(5,2,1)`、`(5,7,0)`、`(4,6,1)`。每组交付 `64 × D` 项，以 50,000 个调度步为限，之后继续检查空队列。事件桥按单槽计。

## 硬件图与实测

以下保留第三阶段 Python 原型的复测命令及原始测量。从仓库根运行，前两条只需 Python 3.10+。外部验收使用 Python 3.14.4、Icarus Verilog 12.0 和 Yosys 0.52，`iverilog`、`vvp`、`yosys` 需在 PATH 中。

```sh
python3 -m experiments.syntax examples/storage/fifo.xum -P D=5 -P W=17
python3 -m experiments.syntax examples/storage/async_fifo.xum -P D=8 --emit ir
python3 -m unittest discover -s experiments/syntax -t .
python3 -m experiments.syntax.check_ram
python3 -m experiments.syntax.check_fifo
python3 -m experiments.syntax.check_channels
python3 -m experiments.syntax.check_storage_netlists
python3 -m experiments.syntax.probes
```

[存储节点](../experiments/syntax/memory.py)和[通道节点](../experiments/syntax/channels.py)都经[图校验](../experiments/syntax/verify_ir.py)。`--emit ir` 的 `memories` 记录域、字宽、深度、地址宽度、读模式与延迟、使能、写数据和掩码。`channels` 记录两域、协议、端点输入、深度、同步级数、复位策略以及适用时的载荷和指针宽度。表达式编号索引 `nodes`，读口和通道输出出现在 `signals`。两个 RTL 输出器分别负责[存储](../experiments/syntax/sv_memory.py)与[通道](../experiments/syntax/sv_channels.py)。第一阶段二态测试求值器没有这些存储和事件语义。

| 独立检查 | 本次通过 |
| --- | --- |
| [RAM](../experiments/syntax/check_ram.py) | 3 种读模式 × 深度 1、3、5、8、9 × 字宽 1、8、17，共 45 组、5,391 个激励样本 |
| [同步 FIFO](../experiments/syntax/check_fifo.py) | 6 种深度 × 字宽 1、8、17，共 18 组、5,964 个激励样本 |
| [跨域通道](../experiments/syntax/check_channels.py) | 1 个事件桥，加上深度 2、4、8 × 字宽 1、8、17 的 9 个异步 FIFO |
| [综合网表重放](../experiments/syntax/check_storage_netlists.py) | 8 位 RAM 三种读模式各测深度 5、8，8 位同步 FIFO 六种深度，事件桥和 8 位异步 FIFO 三种深度，共 16 份 |
| [故障注入](../experiments/syntax/probes.py) | 满时仍就绪、错误回绕、错误同址转发分别在样本 4、25、3 检出。阻塞时擅自确认和翻转载荷位均在第 0 项检出 |

[存储单元测试](../experiments/syntax/test_memory.py)覆盖端口、宽度、同域检查和 IR 损坏。保持接口不变，把 `read_old` 改到 `read_new` 再改回，子模块及其调用者均重建。[通道单元测试](../experiments/syntax/test_channels.py)检查目的块在前、两个通道共用释放链、非法深度与修复。增量和干净构建的 RTL、IR 与错误信息一致。

### 综合结构

以下均为 8 位数据，事件桥无载荷。先检查 `memory_collect` 后的 `$mem_v2`。RAM 额外经过 `memory_dff` 和 `memory_share`。再记录 `synth -noabc` 后通用单元总数与其中的 DFF 数。网表重放要求通用映射后不再含 `$mem*`，有 DFF，并且只给 Icarus 传入网表和原测试台。

| RAM 读模式或对照 | D=5 存储形状 | 单元 / DFF | D=8 存储形状 | 单元 / DFF |
| --- | --- | ---: | --- | ---: |
| `read_old` | 5×8，1 读 1 写 | 158 / 48 | 8×8，1 读 1 写 | 217 / 72 |
| `read_new` | 5×8，1 读 1 写 | 205 / 48 | 8×8，1 读 1 写 | 264 / 72 |
| `read_now` | 5×8，1 读 1 写 | 150 / 40 | 8×8，1 读 1 写 | 209 / 64 |
| 手写全数组复位对照 | 8×8，1 读 9 写 | 280 / 72 | 8×8，1 读 9 写 | 287 / 72 |

这两组配置中，同址新值转发比读旧值各多 47 个通用单元，DFF 数不变。全数组复位对照改变了未写位置和复位后的读值，仅用于观察结构代价。深度 5 的对照已扩到 8 行。

| 深度 | 同步 FIFO 单元 / DFF | 异步 FIFO 单元 / DFF |
| ---: | ---: | ---: |
| 1 | 28 / 9 | 不支持 |
| 2 | 61 / 21 | 78 / 38 |
| 3 | 105 / 32 | 不支持 |
| 4 | 未测 | 134 / 62 |
| 5 | 170 / 52 | 不支持 |
| 8 | 216 / 77 | 230 / 102 |
| 9 | 271 / 88 | 不支持 |

两种 FIFO 均保留与参数相符的单读单写存储，异步 FIFO 另查组合读和时钟写。事件桥无数组，共 26 个单元，其中 14 个 DFF。

**验证边界。** 有限轨迹和零延时网表重放覆盖数字行为。尚未做全状态形式证明、工艺库映射、目标 RAM 推断、布局布线、格雷总线偏斜约束、恢复与移除时间或亚稳态验证。`ASYNC_REG` 属性和功能仿真无法替代目标 CDC 检查。本阶段的网表经 SystemVerilog 和 Yosys 生成。[第四阶段](compiler-evaluation.md#rtlil-评估)又用相同测试台验证了字级与门级直出路径。二态本机原型尚不支持存储器或跨域通道。
