# Xumi 实验库

**显式选用。** 这里是 1.0.0 宽参数范围的实验实现。包含原先的 42 个试用组件，也保留另三个组件的宽参数对照。它们不进入[正式库](../../stdlib/README.md)或发行包。实验根保留原逻辑名以便迁移。用 `--library-root experiments/stdlib` 或 `python3 -m xumi_tools catalog list --catalog experiments/stdlib/catalog.toml`，不要同时传入两个声明同名键的目录。查看[有效位修复](../../docs/f54-fix.md)后，在工程副本中检查实际参数、来源、资源及锁。重放发布前的原始结果应检出 `v1.0.0`。

[14 组试用库的 45 个公开组件](std/README.md)支持[逻辑导入](../../docs/logical-libraries.md)。原有七个模块复用同一份源码。新增三项和[调用示例](../../examples/std/README.md)见[第 22 阶段实测](../../docs/stage-22.md)。[验证工具](verification/README.md)单独列出。

`trial/` 仅含普通 Xumi。每个文件只有一个模块，文件名与模块同名，无传递依赖。可从[库声明](trial.xum)按相对路径导入 Trial，见[最小调用方](../../examples/imports/Widen.xum)和[自定义库教程](../../docs/source-libraries.md)。原来按需传入 `--lib` 的方式仍然可用。试用接口随仓库修订固定，暂不承诺兼容。源码均来自本仓库，未另附第三方库或单独的再分发许可。复用前请确认仓库授权。见[收录条件](../../docs/stdlib-plan.md)和[实测范围](../../docs/stage-13.md)。

从仓库根运行 `cargo build --locked --release`，然后验证[带饱和标志的一级缓冲](examples/LimitStage.xum)。

```sh
target/release/xumi experiments/stdlib/examples/LimitStage.xum \
  --lib experiments/stdlib/trial/XNarrow.xum --lib experiments/stdlib/trial/XStored.xum \
  --lib experiments/stdlib/trial/XExtend.xum --sim experiments/stdlib/examples/short.jsonl
```

第 3 拍旧值 127 受阻。第 4 拍交付 127，同时用 −128 替换它，输出十位补码 896 和饱和标志 1。第 9 拍输入恰为 −128，结果相同而标志为 0。将 `--sim experiments/stdlib/examples/short.jsonl` 换成 `--emit netmap` 查看调用点、参数、源文件摘要与四种输出位置。

## 无状态组件

均为组合逻辑，每组输入立即对应一组输出，不含时钟、状态或写回。参数均为正整数。端口传输无符号位型，带符号含义按二进制补码解释。通常要求输入位值已知，尤其不能用掩码替换来消除未初始化的旧值。XNarrow 的未知位另有[专项验证](../../docs/narrow-fix.md)。

| 文件和默认参数 | 输入与输出 | 硬件与使用边界 |
| --- | --- | --- |
| [XMaskMerge](trial/XMaskMerge.xum) W=8 | `prior`、`replacement`、`mask` 各 W 位。掩码为 1 的位选新值，为 0 选旧值。掩码未知但两侧为同一已知位时保留该位。`merged` 为 W 位，`changed` 仅当实际改变至少一位为 1 | 逐位选择和变化归约。无存储。写一清零、冲突优先级和使能由调用者指定 |
| [XExtend](trial/XExtend.xum) W=8、E=8 | `data_in` 为 W 位。`zero_ext` 补零，`sign_ext` 复制符号位。均为 W+E 位，E ≤ W | 常量与扇出接线。E 是新增宽度。不能缩位、改变小数点或单次超过两倍宽度 |
| [XNarrow](trial/XNarrow.xum) W=10、N=8 | 2 ≤ N < W。`data_in` 为 W 位，`low_bits` 取低 N 位，`saturated` 夹至 [−2^(N−1), 2^(N−1)−1] 后输出 N 位。`clipped` 标记越界 | 仅丢一位时直接比较两个符号位。丢多位时，检查被丢弃位和保留符号是否同时含 0 和 1。无舍入，不改变小数点，不能当无符号饱和 |

## 单钟流控

均为 `clk` 上升沿、`rst` 同步高有效。状态在首次复位前无保证。复位沿取消在途项，禁止将该沿的输入或输出计为交付，复位不会组合遮蔽引脚。其余沿以沿前的有效和就绪同为 1 计一次交付。阻塞时生产者须保持有效和整字载荷。三者均可每拍交付一项，均有反向组合路径，不用于跨域或切断就绪路径。

- [XRoundRobin](trial/XRoundRobin.xum) 的 W 默认 8。两路 `valid_a/data_a`、`valid_b/data_b` 争用一个 `offer/payload`，载荷宽 W 位。`source_b` 指示选择 B。输出 `take_a/take_b` 是分给相应输入的**就绪**，还要与该路有效相与才算接受。两路均空时选择 A，`payload=data_a`，`take_a=sink_ready`。复位后同争先 A，交付后优先另一方，停顿时锁定获选方。一个偏好位和选择器，前向零拍，不存载荷，不支持撤单和按包锁定。
- [XStored](trial/XStored.xum) 的 W 默认 8。接收 `valid_in/data_in` 并返回 `ready_in`，输出 `valid_out/data_out`，下游给 `ready_out`。容量一项，最早下一沿交付，满时可同拍出旧入新。W 位载荷加一个有效位。空槽暴露最后一次接收值，复位清零。要求空时引脚为零的工程应在边界遮蔽，见示例。
- [XFifo](trial/XFifo.xum) 的 W 默认 8，D 默认 3。端口同 XStored，另有 `bits(D)` 位占用量 `used`。深度 D 可为一或非二次幂。空时不直通且输出零，最早下一沿交付，满替换时沿前读旧项。一个异步读、同步写的 D×W 位数组，加两个 `bits(D−1)` 位指针和占用量，`bits(0)=1`。复位清控制并抑制写入，保留数组。不能当清密存储，不能据此假定推断同步读块 RAM。

## 单位电平跨域

[XLevelSync](trial/XLevelSync.xum) 用 `clk_src` 上升沿寄存 `data_in` 至 `held_out`，`rst_src` 同步高有效。目的域 `clk_dst` 下降沿经两级采样到 `seen_out`。同时沿采样旧源值。`rst_dst_n` 低时异步置复位，撤销后前两次下降沿释放，第三次开始采样，第四次可见稳定电平。两域分别复位。一个源寄存器、两级采样和两级释放。仅用于保持足够久的独立一位电平，无逐事件交付保证。短脉冲可能完全漏掉。相关多位数据须用握手或异步 FIFO。同步属性、时钟约束、布局及物理可靠性须在目标器件上复核。

以上流控、队列和同步器分别改自本仓库基线 `f3d6050` 的 [Grant](../../examples/round_robin/Grant.xum)、[Elastic](../../examples/elastic/next.xum)、[Fifo](../../examples/storage/fifo.xum) 和 [LevelBridge](../../examples/clocks/level.xum)。原文件保留作对照。
