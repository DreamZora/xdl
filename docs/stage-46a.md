# 46a · 单时钟流与队列标准库

[std.queues](../experiments/stdlib/std/queues.xum) 提供五个普通 Xumi 模块。需要同步读队列时可用 XSyncFifo，组合读仍选 [XFifo](../experiments/stdlib/trial/XFifo.xum)。小队列替换的面积有增长，UART 与 RLE 原工程均保留。接口供显式导入试用，尚未冻结。没有新增语言或后端特例。

## 接入与共同约定

在源文件首行写 `import std.queues as Q`，在对应的 `sync` 中调用。完整可编译示例 [SampleTap](../experiments/stage46a/SampleTap.xum) 将两路输入按次序配对，一路记录原始字，一路形成低八位和。两端可以分别停顿。

```sh
target/release/xumi experiments/stage46a/SampleTap.xum \
  --library std.queues=experiments/stdlib/std/queues.xum --emit sv
```

- 所有参数均为正整数。载荷使用 `uint` 保留位型，时钟为 `clk: clock`，控制端口为 `bit`。仅限同域。状态在上升沿更新，高有效 `rst` 同步复位优先，复位沿取消全部在途项，不计输入或输出。第一次复位前状态无保证。取消无法追回此前已交付的副本。
- 握手遵循沿前 `valid & ready`。生产者在未被接收时保持有效与载荷，复位可取消。每路输出的 `valid=0` 时数据为零。XSkid 有直通，复位沿后输入仍可直接出现在引脚。XDelay 另用统一使能。
- 表中延迟按从第 k 沿接收到最早交付的沿差计算，均为无阻塞、其他必要输入同时到达时。五项均可每拍处理一项，分发按一整个输入、配对按一整对计。下游可能无限期阻塞。

| 模块与默认参数 | 容量和最小延迟 | 源码中的状态 | 接线取舍 |
| --- | --- | --- | --- |
| [XSyncFifo](../experiments/stdlib/std/XSyncFifo.xum) W=8, D=3 | D 项，1 拍 | D×W 位存储，W 位预取值，`bits(D)` 位计数，两枚 `bits(D−1)` 位指针 | 满时可换项，反压有组合通路 |
| [XSkid](../experiments/stdlib/std/XSkid.xum) W=8 | 1 项，0 拍 | W+1 位 | 空槽前向直通，反压只看寄存占用 |
| [XFork2](../experiments/stdlib/std/XFork2.xum) W=8 | 1 个共享字，1 拍 | W+2 位 | 下游独立确认，最后一次确认可同时换项 |
| [XJoin2](../experiments/stdlib/std/XJoin2.xum) A=8, B=8 | 每路 1 项，1 拍 | A+B+2 位 | 双输入各自接收，联合交付可同时补任一或两路 |
| [XDelay](../experiments/stdlib/std/XDelay.xum) W=8, N=2 | N 级，N 个使能沿 | N×(W+1) 位 | 统一推进或冻结，不能独立压停某一级 |

### 引脚和几个容易错的边界

**XSyncFifo 和 XSkid** 的输入为 `valid_in, data_in[W], ready_out`，输出为 `ready_in, valid_out, data_out[W]`。XSyncFifo 另输出 `used[bits(D)]`。空 FIFO 收到新值，即使下游就绪也在下一沿才交付。预取地址是本沿更新后的队首，`read_new` 保证空写或只剩一项时的同拍出入能读到新数据。旧项按沿前值交付，预取不增加容量。复位清计数和指针，RAM 内容不清，空时屏蔽未写位置。D=1 时源地址仍有一位。

空 XSkid 可在同一沿接收并交付，也可在下游突然阻塞时存下该项。满槽释放沿不接收，下一沿恢复。需要两向都隔断组合通路可选 [XCutReady](../experiments/stdlib/std/XCutReady.xum)，须预算两槽和一拍延迟。

**XFork2** 输入 `valid_in, data_in[W], ready_a, ready_b`，输出 `ready_in` 和两组 `valid_a, data_a[W]`、`valid_b, data_b[W]`。一方已收、另一方仍受阻时，已收一方无效，未收一方保持原字。两路 ready 都可能影响上游。需要选择其中一个接收端时，应由调用方决定路由。

**XJoin2** 输入 `valid_a, data_a[A], valid_b, data_b[B], ready_out`，输出 `ready_a, ready_b, valid_out, data_out[A+B]`，A 位在高端。单路提前到达最多缓存一项。没有标签匹配、超时或乱序重排。若要从两路中轮选一路，可用 [XRoundRobin](../experiments/stdlib/trial/XRoundRobin.xum)。配对和轮选的交付粒度不同。

**XDelay** 输入 `advance, valid_in, data_in[W]`，输出 `valid_out, data_out[W]`。只在 `advance=1` 的沿消费旧输出并移入新输入，`valid_in=0` 也推进一个空泡。冻结时整条链保持，输出持续有效不可重复计数。N=1 在接收沿后可见，最早下一使能沿消费。SampleTap 用 `!delay.valid_out | ready_sum` 推进并同时告知上游，避免下游等有效、上游等就绪的死锁。实现的中间拼接宽度为 (N+1)×(W+1)，选参要考虑工具的位宽限制。

## 验证与代价

[事前约定](../experiments/stage46a/README.md) `0c4a59b`、实现 `1f6c33a`、判据与工程 `cfaa5a8`、硬件检查 `6e22541`、[结果](../experiments/stage46a/results.json) `51c2b08`。16 个正例包含 11 档独立组件、1 个组合调用、2 个原工程和各自替换版。每个单件与组合调用 400 沿。逐沿比较全部输出，首个复位前引脚除外。正例合计 28,536 沿，每条路径独立核对。

- [独立模型](../experiments/stage46a/oracle.py) 跟踪已接收的令牌，覆盖 1 位、非等宽配对、深度 1/2/5、延迟 1/3、同拍出入与中途复位。SampleTap 另按两输入实际接收顺序核对两输出，含 210 次记录和 205 次求和交付。不同分支延迟下复位取消的在途数量可以不同。末段全部排空。
- 仅改导入和队列实例。[UART](../examples/uart/UartTx.xum) 以 8 位深度 2 替换 Fifo2，在 7,765 沿中按线电平和帧时间比较，突发覆盖全部 256 字节、253 次满交换，复位另取消 3 项。[BufferedRle](../examples/rle_fifo/BufferedRle.xum) 的 17 位深度 3 队列由组合读改为同步预取，4,103 沿覆盖 3,838 输入字节、206 游程、39 完整交付帧，复位丢弃 3 字节。
- 解释器和四格式综合前后均检出 5 个行为故障。错用 `read_old` 在第 2 沿后读到未写单元，解释器报 `E_UNINITIALIZED`、硬件为 X。旁路未捕获也在第 2 沿后暴露。快端重复消费、配对丢单和延迟忽略使能均在第 3 沿后首差。另核对 8 个零参数、未绑定逻辑键、5 次单独编辑引起的旧映射拒绝及还原。
- 额外使用已有 ORC 构建独立运行 9 个正例与 4 个故障，含 RAM 的 8 组明确收到 `E_TARGET`，不计为仿真通过。编译器和库文件摘要见归档。

每格为触发器数 / 组合单元数 / 最长组合级数。Yosys 0.52，`synth -flatten -noabc`，按单比特通用逻辑统计。SystemVerilog 与 Verilog 分别回放，表内这三项统计相等，合并展示。

| 调用或参数 | SV 与 V | 字级 RTLIL | 门级 RTLIL |
| --- | --- | --- | --- |
| UART 原工程 | 33 / 79 / 14 | 33 / 79 / 14 | 33 / 81 / 14 |
| UART 同步预取 | 43 / 98 / 12 | 43 / 121 / 13 | 43 / 122 / 13 |
| RLE 原工程 | 93 / 320 / 20 | 93 / 320 / 20 | 91 / 310 / 20 |
| RLE 同步预取 | 108 / 342 / 20 | 108 / 392 / 20 | 108 / 384 / 20 |
| SampleTap | 133 / 262 / 13 | 133 / 309 / 14 | 133 / 287 / 14 |
| XSyncFifo W=17 D=5 | 111 / 196 / 11 | 111 / 246 / 12 | 111 / 256 / 11 |
| XSkid W=13 | 14 / 32 / 3 | 14 / 32 / 3 | 14 / 32 / 3 |
| XFork2 W=11 | 13 / 32 / 6 | 13 / 32 / 6 | 13 / 32 / 6 |
| XJoin2 A=5 B=12 | 19 / 25 / 4 | 19 / 25 / 4 | 19 / 25 / 4 |
| XDelay W=13 N=3 | 42 / 13 / 1 | 42 / 13 / 1 | 42 / 13 / 1 |

XSyncFifo 的同步读由外置读寄存器和同址转发实现。综合前双 RTL 与字级直出检查单个 1R1W 存储，门级直出核对 D×W 个带使能的存储触发器。综合后 XSkid 的反向通路切断，XSyncFifo 的反向通路保留一级。这里的门数与深度不证明具体器件的块 RAM 推断、频率或时序收敛。除 FIFO 的两个现有工程外，其余四项共同接入一个示例，独立保留工程与跨领域迁移收益仍需分项验证。
