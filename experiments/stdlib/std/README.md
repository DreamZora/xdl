# 按用途导入 Xumi 实验组件

[第 80 阶段开发分支](../../../docs/stage-80.md)新增四个全已知输入的兼容参数点。XExtend 的 (W,E) 限 (8,3)、(16,3)，XNarrow 的 (W,N) 限 (9,8)、(13,8)。默认参数均在新增范围之外。RC1 的兼容声明保持不变。

[第 75 阶段兼容范围](../../../docs/stage-75.md)只覆盖 `std.flow.XStored` 在 W=1…16、首次同步复位后、已知输入下的接口与行为。该候选包内其他组件和更宽的单槽仍试用。查阅[逐项合同](../../stage75/contracts.md)和[迁移方法](../../../docs/stage-75.md#使用和回退)。

在工程里显式绑定逻辑键，文件内写 `import`，实例按局部名选模块。以下从仓库根构建并运行[掩码选择例](../../../examples/std/MaskedPick.xum)。

```sh
cargo build --locked --release
target/release/xumi examples/std/MaskedPick.xum \
  --library std.bits=experiments/stdlib/std/bits.xum --sim examples/std/MaskedPick.jsonl
```

`import std.bits as B` 使本文件可写 `B.XFirstOne[W = W]`。旧版编译器把 `bits` 作为保留字，开发版也可省略别名，直接写 `bits.XFirstOne`。普通末段可直接用，如 `import std.flow` 后写 `flow.XStored`。绑定键决定库身份，声明名 `Bits`、局部名 `B` 和键 `std.bits` 各有用途。命令末尾改成 `--emit sources` 查看实际文件、摘要及绑定。

## 硬件索引

[目录工具](../../../docs/stage-46f.md)可检查 14 组库、45 个公开组件和本地用户库。在同一版本编译器上查询实际位宽和约束。

```sh
python3 -m xumi_tools catalog list --catalog experiments/stdlib/catalog.toml
python3 -m xumi_tools catalog show --catalog experiments/stdlib/catalog.toml std.words.XWindow -P W=65 -P N=7
python3 -m xumi_tools catalog check --catalog experiments/stdlib/catalog.toml
```

| 绑定键 | 声明文件 | 公开组件与选择条件 | 调用例 |
| --- | --- | --- | --- |
| `std.bits` | [bits.xum](bits.xum) | [XMaskMerge](../trial/XMaskMerge.xum) 按位替换，[XFirstOne](XFirstOne.xum) 取最低置位 | [MaskedPick](../../../examples/std/MaskedPick.xum) |
| `std.numeric` | [numeric.xum](numeric.xum) | [XExtend](../trial/XExtend.xum) 零扩与符号扩展，[XNarrow](../trial/XNarrow.xum) 截低位与补码饱和，[XRoundEven](XRoundEven.xum) 最近偶数舍入 | [Quantize](../../../examples/std/Quantize.xum) |
| `std.flow` | [flow.xum](flow.xum) | [XStored](../trial/XStored.xum) 单槽可替换，[XCutReady](XCutReady.xum) 双槽切断就绪通路 | [StoredFifo](../../../examples/std/StoredFifo.xum)、[GrantPair](../../../examples/std/GrantPair.xum) |
| `std.storage` | [storage.xum](storage.xum) | [XFifo](../trial/XFifo.xum) 同域 D 项，异步读、同步写，满时可替换 | [StoredFifo](../../../examples/std/StoredFifo.xum) |
| `std.arb` | [arb.xum](arb.xum) | [XRoundRobin](../trial/XRoundRobin.xum) 双源轮转，停顿锁定来源，不存载荷 | [GrantPair](../../../examples/std/GrantPair.xum) |
| `std.queues` | [queues.xum](queues.xum) | [XSyncFifo、XSkid、XFork2、XJoin2、XDelay](../../../docs/stage-46a.md) 提供同步读队列、直通、分发、汇合和可冻结延时。上升沿、同步高复位。按握手选择寄存与反压通路。只取末级且统一推进时用单个 XDelay 指定深度，可避免[重复屏蔽无效数据](../../../docs/stage-62flow.md) | [SampleTap](../../stage46a/SampleTap.xum) |
| `std.coding` | [coding.xum](coding.xum) | [XBinaryToGray、XGrayToBinary、XOneHotDecode、XOneHotEncode、XMux、XPopCount、XZeroCount、XReduce](../../../docs/stage-46b.md) 均为组合电路。选择器最多 16 路，逆格雷和计数等有 64 位上限，非法选择查看 valid | [Select](../../stage46b/Select.xum) |
| `std.control` | [control.xum](control.xum) | [XModulo、XBoundedCounter、XEdges、XPulseStretch、XStickyBits](../../../docs/stage-46c.md) 同域上升沿、同步高复位。使用使能推进，用粘滞位保留事件 | [BurstMonitor](../../stage46c/BurstMonitor.xum) |
| `std.math` | [math.xum](math.xum) | [XAddCarry、XSubBorrow、XSignedOrder、XMagnitude、XShiftBy、XShift](../../../docs/stage-46d.md) 组合进借位、饱和、补码次序、幅值与移位。动态档 W ≤ 64 | [Butterfly8](../../stage46d/Butterfly8.xum) |
| `std.cdc` | [cdc.xum](cdc.xum) | [XLevelSync](../trial/XLevelSync.xum) 单个稳态电平，独立时钟与复位，可能漏掉短脉冲 | [LevelMonitor](../../../examples/std/LevelMonitor.xum) |
| `std.crossing` | [crossing.xum](crossing.xum) | [XEventBridge、XAsyncFifo、XResetReady](../../../docs/stage-46e.md) 两域上升沿、共享低有效复位各自同步释放。启动等待只给就绪位 | [SensorHub](../../stage46e/SensorHub.xum) |
| `std.product` | [product.xum](product.xum) | [XUnsignedProduct、XSignedProduct](../../../docs/stage-46h.md) 普通部分积树，组合输出 A+B 位。B ≤ 65，须检查映射与逻辑开销 | [Products](../../../examples/stage46h/Products.xum) |
| `std.memory` | [memory.xum](memory.xum) | [XMaskedReadOld、XMaskedReadNew、XBankSplit](../../../docs/stage-46i.md) 单读单写掩码 RAM 和独立组合译码。显式选择同址读旧值或读新值 | [LineTap](../../../examples/stage46i/LineTap.xum) |
| `std.words` | [words.xum](words.xum) | [XWideShift](XWideShift.xum)、[XRotate](XRotate.xum)、[XWindow](XWindow.xum) 按完整距离移位、循环或读写位段。三者均无额外状态。越界循环与越界写保持原数据 | [DispatchRing](../../stage48e/DispatchRing.xum) |

[验证工具另列](../verification/README.md)。每个声明只依赖表中同一行的普通 Xumi 文件。保留相对目录时，旧七项直接共用 [trial 源文件及端口、时钟、资源合同](../README.md)。已用 `Trial` 的工程可保持原状。改用分组时须在整个工程内统一迁移同一份实现的所有者，例如去掉原 `Trial` 导入，将 `Trial.XStored` 改为 `flow.XStored` 并绑定 `std.flow`。同时加载包含相同源文件的两套声明会收到 `E_LIBRARY`。声明里未实例化的模块参与来源核对，不生成该模块的电路。

## 三个新增接口

参数均为正整数。组合接口按已知位值计算，外部引脚用 `uint` 承载位型。位宽受编译器展开和后端的容量限制。

### XFirstOne

`W=8`。输入 `req`、输出 `selected` 各 W 位，输出 `valid`、`multiple` 各一位。空请求时三者为零。有请求时 `valid=1`，`selected` 仅最低置位为 1，两个及以上置位时 `multiple=1`。例如 `req=12` 选中 4。一个 W 位模减、逐位逻辑和非零归约，无时钟和状态。宽输入需留意进位路径。不会编码为整数下标、轮转、锁住请求或清除请求源。

### XRoundEven

`W=10, F=3`，要求 `1 ≤ F < W`。输入 `data_in` 为 W 位补码整数 x。组合输出 `rounded` 为 W−F+1 位补码，取 x / 2^F 的最近整数，正负恰好居中均选偶数。`inexact` 在被丢弃的 F 位非零时为 1。默认输入 4、−4、12、−12 分别得到 0、0、2、−2，最大正数 511 得到 64。符号扩展在加一之前，保留正向进位。代价为低位归约、判定、选择与递增，无额外拍数和存储。无符号舍入、朝零截断、限幅须另选策略。需要补码饱和时再调用 `XNarrow`。

### XCutReady

`W=8`。与 `XStored` 同引脚。输入 `clk`、`rst`、`valid_in`、W 位 `data_in` 与 `ready_out`，输出 `ready_in`、`valid_out` 与 W 位 `data_out`。在 `clk` 上升沿以沿前有效且就绪交付。生产者受阻时必须保持有效及整字。首次同步高有效复位前状态无保证。复位沿清空两槽及载荷、取消所有交付，沿前引脚仍可能有效。空时输出零，无直通。第 k 沿接受的首项最早在 k+1 沿交付。两个 W 位字加两位占用状态及数据选择器，适用于同域能容忍额外容量和反压的链路。

| 沿前占用 | `ready_in` | 下游就绪时 | 下游阻塞时 |
| --- | --- | --- | --- |
| 0 | 1 | 只可入 | 只可入 |
| 1 | 1 | 出旧项，可同时入新项 | 可入第二项 |
| 2 | 0 | 只出旧项，下沿恢复接收 | 保持两项 |

无阻塞时可每拍一项。满槽释放沿有一次输入停顿，`ready_out` 到 `ready_in` 无组合依赖。要求满时同拍出入可用 `XStored` 或 `XFifo` 并预算反向组合路径。空槽 `XStored` 仍暴露最后接收值。替换时还须复核无效期数据。

## 版本与证据

分组与新增模块见 `18e3432`，均为仓库内实现，无额外第三方库。使用与再分发前请核对仓库授权。[调用命令](../../../examples/std/README.md)、[输入摘要](../../stage22/results.json)和[综合对照](../../../docs/stage-22.md)按修订固定。该轮的三项新增接口仍试用。后续单槽兼容结论见页首。
