# XDL 标准库

使用当前主分支构建的 `xdl`，显式传入 `--library-root stdlib`。用 `python3 -m xdl_tools catalog list --std` 列出公开接口。当前 4 个库键下有 6 个普通 XDL 模块。

**位宽由调用方决定。** 满足结构条件的参数可以例化。在模块声明的验证范围外会收到 `NOTICE N_UNVERIFIED_PARAMS`，仍可编译、仿真和导出。下列范围对已知输入成立，时序模块从首次复位后使用。工具容量和目标后端限制仍适用。

| 组件 | 可例化条件 | 默认值 | 已声明的验证范围 |
| --- | --- | --- | --- |
| [std.flow.XStored](std/XStored.xdl) | W 为正整数 | W=8 | W=1…16 |
| [std.numeric.XExtend](std/XExtend.xdl) | W 和 E 均为正整数，E 可以大于 W | W=8，E=3 | (W,E) 为 (8,3)、(16,3) |
| [std.numeric.XNarrow](std/XNarrow.xdl) | 1 ≤ N ≤ W | W=9，N=8 | (W,N) 为 (9,8)、(13,8) |
| [std.numeric.XRoundEven](std/XRoundEven.xdl) | 1 ≤ F < W | W=10，F=3 | (W,F) 为 (10,3)、(34,8) |
| [std.bits.XMaskMerge](std/XMaskMerge.xdl) | W 为正整数 | W=8 | W=8、32 |
| [std.queues.XDelay](std/XDelay.xdl) | W、N 为正整数 | W=8，N=2 | (W,N) 为 (8,2) |

- XStored 是上升沿单槽寄存器，W+1 位状态，同步高复位优先。无直通，最早下一沿交付，满槽可同拍替换。ready 组合反传，空槽保留末次载荷，使用时检查 valid。
- XExtend 同时给出补零和符号扩展，两个输出都是 W+E 位。纯组合接线，无复位或状态。
- XNarrow 同时提供低位、补码饱和结果和截限标志。N=W 时直通，标志为 0。N=1 时补码范围为 −1 和 0。普通窄化使用组合比较与选择，无状态。不能先截掉高位再判断是否越界。
- [XRoundEven](../docs/stage-92-round.md) 把输入当成 W 位补码，除以 2 的 F 次方后取最近整数，恰好一半时取偶数。rounded 多留一位进位，宽 W−F+1。inexact 表示被舍位不全为零。纯组合加法和选择。需要饱和时按完整输出宽度另接 XNarrow。部分未知位可能使结果更保守。
- [XMaskMerge](../docs/stage-92-mask.md) 按掩码逐位选择，1 取 replacement，0 取 prior。changed 表示至少一位改变。纯组合选择与归约，无写入。未知掩码保留两侧相同的已知位。W≤64 按位选择，超出后使用向量逻辑。映射后的 LUT 和带写使能寄存器的仿真模型可能改变含未知位的行为。需要查未知来源时先看原始输出。
- [XDelay](../docs/stage-92-delay.md) 使用 N×(W+1) 位寄存器，上升沿同步高复位优先。advance=1 时全链前进，含本次输入沿在内第 N 个推进沿后可见，advance=0 时整链保持。空泡输出为零，会有组合屏蔽开销。没有 ready，末端未消费而继续前进会丢弃数据。按完整状态和中间节点宽度判断 ORC 适用性。

用[完整调用例](../experiments/stage91/widths/Limit.xdl)把 26 位输入限到 8 位。标准输出只含 Verilog，提示发往标准错误。

```sh
cargo build --locked --release --bin xdl
target/release/xdl experiments/stage91/widths/Limit.xdl --library-root stdlib -P W=26 -P N=8 --emit v
```

[组合例](../examples/std/Blend.xdl)把舍入、逐位合并和两级延迟串起来。第 3 拍暂停时组合结果已是 162。第 4、5 拍沿后依次输出 160、162，第 6 拍沿后为空泡。

```sh
target/release/xdl examples/std/Blend.xdl --library-root stdlib --sim examples/std/blend.jsonl
```

[1.0.1 发行包](../docs/1.0.1.md)只含前三项，接受对应的 20 组验证点，不能解析新属性。请将开发版编译器和当前库配套使用。当前默认值与 1.0.1 相同，沿用 1.0.0 默认值的工程请显式传入 `XExtend` 的 E=8 和 `XNarrow` 的 W=10。即使没有使用新成员，std.numeric 的索引也有变化。换库后[核对来源与接口并更新工程锁](../docs/stage-92-integration.md)。旧版试用组件留在[实验目录](../experiments/stdlib/README.md)，不要叠加有重复键的目录。详见[参数规则与验证](../docs/stage-91-parameters.md)。
