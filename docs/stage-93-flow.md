# 第 93 阶段　按握手和存储结构选缓冲

**开发版收录 `flow.skid`、`flow.cut_ready`、`queues.fifo`、`queues.sync_fifo`。** 要保持 UART 和游程输出原本的逐拍行为，选对应深度的 `fifo`。两槽特化使 UART 的总单元和寄存器恢复到手写水平。若要切断反向组合路径，就需要接受满槽弹出当拍的回压。需要同步读才选 `sync_fifo`，浅层的通用单元与状态更多。

[三种槽的 11 拍例子](../experiments/stage93/flow/README.md#三种缓冲器的同一组输入)里，第 2 拍就能看见直通与先存的区别。下面的四级调用将这四项串起来，新工程用开发版 `xumi` 和显式库根即可运行。

```sh
target/release/xumi experiments/stage93/flow/edit/usinglib/final.xum --library-root stdlib --sim experiments/stage93/flow/edit/usinglib/smoke.jsonl
```

## 为什么分别收录

同钟、上升沿、同步高复位优先。沿前两端握手决定交付与接收，复位沿两者都不计，清空在途项。接收端阻塞时发送方保持请求。新组件都保证无效载荷为零。下表成本为 W=8 的 SystemVerilog 用 Yosys 0.52 执行 `synth -flatten -noabc` 后的总单元 / 触发器位，排除层次标记，队列保留 used 输出。

| 组件 | 选择依据 | 已测代价 |
| --- | --- | ---: |
| [stored](../stdlib/std/stored.xum)，原有 | 单槽，最早下一沿交付，满时同拍替换，ready 组合反传，空槽保留末字 | 12 / 9 |
| [skid](../stdlib/std/skid.xum) | 空槽数据和 valid 直通，遇阻暂存一项，ready 无反传 | 31 / 9 |
| [cut_ready](../stdlib/std/cut_ready.xum) | 两槽，切断数据、valid 与 ready 组合路径，未满时可每拍进出 | 49 / 18 |
| [fifo](../stdlib/std/fifo.xum) | D 槽，满时可同拍替换，ready 反传，空时不直通。D=2 用双寄存器，其余用组合读 | D=2 为 51 / 18，D=3 为 105 / 32 |
| [sync_fifo](../stdlib/std/sync_fifo.xum) | 同样的外部握手；同步读取下一队首，同址写入转发新词，预取计入容量 | D=2 为 79 / 28，D=3 为 124 / 38 |

`W` 和队列的 `D` 都是正整数，默认分别为 8、3。两队列 `used: uint[bits(D)]` 都计入当前首项，预取不扩容。D=1 每次替换都读写同一地址，沿前交付旧项，沿后必须能看见新项。队列复位清空逻辑占用，不承诺擦除 RAM。跨域传输、异步复位及需观察无效周期底层数据的工程另选实现。同步读口不能证明器件推断出块 RAM；这里只验数字行为和通用综合。

从历史实验迁移时，把 `std.queues.XSkid` 改为 `std.flow.skid`，`std.flow.XCutReady` 改为 `std.flow.cut_ready`，`std.storage.XFifo` 改为 `std.queues.fifo`，`std.queues.XSyncFifo` 改为 `std.queues.sync_fifo`。把新全名拆成文件开头的 `import std.flow` 或 `import std.queues` 和正文的 `flow.skid` 等引用。改用正式根，更新依赖锁和实例映射。旧目录仅用于历史回放，不与正式根叠加。两个 [fifo 私有实现](../stdlib/std/queues.xum)由库声明绑定，不能从调用方直接导入。

## 四轮依据

1. **引脚。** [预登记](../experiments/stage93/flow/README.md) `bf0102bf`，候选实现 `81183966`。以 `728c782b` 的原队列和公开工程为基线，沿用开发版小写 stored。[28 组最小例](measurements/stage-93/flow/verification.json)共 14,211 拍。W=1 对三种槽的 14 个可见状态和两队列 D=1、2、3 的各 25 个状态，逐一施加 16 种输入，共 1,024 个状态与输入组合。W=8、17、65 另测长流、回绕、停顿和复位。超出[声明覆盖](../stdlib/README.md)的合法参数保留提示。14 例缺库根、零宽、零深、错宽均在对应调用处或形参处报错。W=8 的九种接法把 ready_out 错接到 valid_in，全部产生首差，skid 在第 5 拍沿后仍可接收，本应回压。
2. **两类工程。** [UART 与游程输出](../experiments/stage93/flow/projects/README.md)共 15 种接法、3,687 拍和 15 次接线注错，归档 `780c882b`。UART 复现原先双槽 112 / 33 换旧环形队列 123 / 36。移除适配器不降，改用两个状态标志及两份载荷后回到 112 / 33，代价是最长组合级数从 12 回到 14。RLE 保留 D=3 的环形缓冲，维持 413 / 93。两处都核对实际交付及复位取消。skid 将两处首次交付提前一拍。cut_ready 使 UART 第四字节接收由第 33 拍改为第 34 拍。sync_fifo 保持时序，但变为 141 / 43 和 450 / 108。
3. **[保留工程](../experiments/stage93/flow/hold/README.md)。** 登记 `5fc5474e` 早于冻结，揭题 `076a7b05`。纸带打孔机的首稿误用保留词 low，改成 low_bits，四个组件无需修改。四种接法共 1,107 拍，各打出 147 列，复位分别取消 1、2、5、5 列。20 次故障均命中独立首差预期，回退后轨迹恢复。候选与正式根均对 28 组最小例和 4 组保留题核对解释器、显式事件、四种输出综合前后及源映射。32 组中 16 组 ORC 共 6,347 拍通过，含 RAM 的 16 组强制 ORC 报 E_TARGET。上述 15 种工程接法另有 9 组 ORC 通过，6 组因 RAM 拒绝。
4. **[独立修改](../experiments/stage93/flow/edit/task.md)。** `a96de9e3` 先冻结任务、模板、独立预期。两份独立首稿都在十分钟内通过编译，诊断为空，未修订，未改题面外的工程文件。[手写](../experiments/stage93/flow/edit/manual/first.xum) 53 行、75 秒，[调用库](../experiments/stage93/flow/edit/usinglib/first.xum) 30 行、71 秒。行数不计空行和整行注释。收卷时统计程序错误地假定单模块 IR 也有 definitions，补读其 module 字段后，两份原稿均通过同一 [2,126 拍](measurements/stage-93/flow/edit.json)，接收 1,143、交付 1,027、复位取消 116。三处中间握手的八种组合全部出现。两版四种输出综合前后均通过。每种写法仅一名作者，模型修订和 token 不可观测，不能判断生产率。

## 多出的门在哪里

四级组合的[成本分解](measurements/stage-93/flow/isolate.json)每次只在临时副本里去掉一处空载归零。原两份答卷同题但内部结构不同，不能直接把此差值全归给库调用。用同一份复用版逐步对照，通用总单元如下。各步都核对 2,126 拍的全部外部引脚。

| 写法 | SV / V | 字级 RTLIL | 门级 RTLIL |
| --- | ---: | ---: | ---: |
| 手写 | 237 | 260 | 251 |
| 复用首稿 | 251 | 274 | 278 |
| 去掉调用方最后一次重复归零 | 251 | 274 | 270 |
| 再取消 skid 的无效归零 | 243 | 266 | 262 |
| 再取消 cut_ready 的无效归零 | 235 | 258 | 254 |
| 再取消 fifo_pair 的无效归零 | 227 | 250 | 246 |

调用方可以直接使用末级的 data_out。后三步各省 8 个组合单元，依赖本题中间载荷只在 valid 时使用，改变了内部引脚合同。正式组件保留归零。双 RTL 复用版有 83 位触发器、11 级组合，手写版 86 位、9 级。手写 C 级用组合读存储，库版 D=2 用两组寄存器，状态及控制不完全相同。

## 组合工程的反馈等待

[实测脚本](../experiments/stage93/flow/measure.py)比较两个独立手写进程和复用进程，在 Linux CPU 5 轮换次序，各跑 101 组。固定前 96 拍，每次从磁盘读入。新进程从启动计时，常驻错误及恢复从保存开始，计至核对 E_NAME 的精确区间或完整轨迹结束。原样重放复用计划；改坏顶层 drive 后修复，只重建顶层，复用版另有五份子定义命中。两窗均有其他任务，以下是非独占观察值，不作正式性能排名。每格为 P50 / P95，单位 ms。

| 来源 | 新进程 | 常驻原样重放 | 诊断 | 恢复 |
| --- | ---: | ---: | ---: | ---: |
| [第一窗](measurements/stage-93/flow/feedback.json)手写 | 1.435 / 2.420 | 0.412 / 0.637 | 0.188 / 0.267 | 0.543 / 0.874 |
| 同版重复 | 1.413 / 4.256 | 0.410 / 0.664 | 0.185 / 0.259 | 0.541 / 0.827 |
| 复用 | 1.826 / 3.910 | 0.564 / 0.840 | 0.284 / 0.394 | 0.730 / 1.149 |
| [第二窗](measurements/stage-93/flow/repeat.json)手写 | 1.574 / 2.623 | 0.460 / 0.734 | 0.203 / 0.274 | 0.604 / 0.937 |
| 同版重复 | 1.594 / 3.988 | 0.456 / 0.747 | 0.197 / 0.288 | 0.597 / 0.915 |
| 复用 | 2.056 / 3.753 | 0.617 / 0.967 | 0.316 / 0.428 | 0.818 / 1.180 |

相比两个手写进程中较慢的 P95，复用版重放多 0.176、0.219 ms，诊断多 0.127、0.140 ms，恢复多 0.274、0.243 ms。各次均超过 5%，复位、交付和错误定位一致。新进程两份手写自身尾部相差 1 ms 以上。常驻手写峰值 5,680～5,964 KiB，复用版 6,144～6,240 KiB。

[同结构对照一](measurements/stage-93/flow/files.json)和[对照二](measurements/stage-93/flow/files_repeat.json)只换调用方式，直接指定六个模块文件与显式指定库根都用同一组电路和激励。与直接文件的两份基线中较慢的 P95 比，逻辑导入重放从 0.779、0.792 ms 增至 0.944、0.965 ms，诊断从 0.317、0.376 ms 增至 0.417、0.460 ms。逻辑导入须另外解析库键、权限和索引，尚未把等待分摊到各个步骤。直接文件接入不提供相同的私有边界，仅用于定位，不能替代正式导入。

## 复测

四个候选、两个私有模块在 `15c9a6bb` 进入[正式根](../stdlib/README.md)。用 Python 3.11 或更高版本运行对照，Yosys 0.52 和 Icarus Verilog 12.0 复核硬件，另建 [ORC](stage-7d3.md) 后按下面的程序路径运行。脚本默认使用 [81183966 冻结的实验根](../experiments/stage93/flow/lib/std/)，前三条显式传正式根。每条正常轨迹分开核对，不把重跑累加为新的覆盖。

```sh
python3 -m experiments.stage93.flow --library-root stdlib --compiler target/release/xumi --orc target/stage92/finalorc/release/xumi
python3 -m experiments.stage93.flow.projects --library-root stdlib --compiler target/release/xumi --orc target/stage92/finalorc/release/xumi
python3 -m experiments.stage93.flow.edit --library-root stdlib > target/flow-edit.json
cmp docs/measurements/stage-93/flow/edit.json target/flow-edit.json
python3 -m experiments.stage93.flow.edit.isolate > target/flow-isolate.json
cmp docs/measurements/stage-93/flow/isolate.json target/flow-isolate.json
python3 -m experiments.stage93.flow.measure
python3 -m experiments.stage93.flow.measure --files
```

另见[保留工程的故障回放](../experiments/stage93/flow/hold/README.md#首次迁移和复测)。计时命令加 `--out target/new-samples.json` 取新样本，按主机可用核心固定亲和性。修改输入、组件、编译器或工具版本后需重新核对结果。
