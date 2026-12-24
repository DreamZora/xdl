# 6c · 单模块主时钟检查

## 验收范围

用[默认 Blink](../examples/blink/next.xdl)、[三入口示例](../examples/timing/Blink.xdl)与 [LevelBridge](../examples/clocks/level.xdl) 验收 L0 源码约束。独立预期见[验收清单](../experiments/stage6c/cases.py)。先固定以下结果，再对真实编译器逐例核对。

| 输入 | 预期 |
| --- | --- |
| 单用 `@period(20ns)`、`timing clock clk = hz(CLK_HZ)` 或 [50 MHz 板文件](../examples/timing/board50.xdlt) | 都只创建一个 `Blink.clk`，周期 20 ns，默认上升沿 0 ns、下降沿 10 ns |
| 三种入口同时使用 | 仍只有一个主钟，保留属性、模块声明和文件三处来源。另有一条参数一致性检查 |
| 原 Blink 改用 [100 MHz 板文件](../examples/timing/board100.xdlt) | 默认 `CLK_HZ` 仍为 50 MHz，须报告板文件的 `require`、参数位置和两个频率。显式传 `-P CLK_HZ=100000000` 后为 10 ns |
| 周期或波形不一致 | 报 `E_TIMING_CONFLICT` 并给出两处来源。交换外置文件加载顺序，结果相同 |
| 0.5 ns 与 500 ps、3 Hz、显式 4 ns 下降沿 | 等价声明合并，3 Hz 对应精确的 1/3 秒，自定义波形保留 |
| 注释、同频不同源、改名为 `period` 和 `timing` 的域 | 注释不建钟，两个时钟输入保持独立，不推断例外，不改变采样沿或跨域检查 |
| 非法属性、量纲、目标、缺文件或超出范围的约束 | 退出非零，指出原因与位置。`tick` 是使能，不得用作主钟 |

```sh
cargo build --locked --release
target/release/xdl examples/timing/Blink.xdl --timing examples/timing/board50.xdlt --emit timing
python3 -m experiments.stage6c --compiler target/release/xdl --json target/6c.json
```

外置约束不得改变硬件图、双格式 RTL 或仿真结果。L0 不执行静态时序分析，不创建假路径。层次连接与接口预算在 [7b](roadmap.md#第七阶段验收) 验收。
