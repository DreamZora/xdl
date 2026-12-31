# 约束时钟，核对每个实例

从仓库根运行。先看 [Blink](Blink.xum) 的 50 MHz 时钟：端口属性 `@period(20ns)`、模块内 `timing clock` 和 [板级约束](board50.xumt) 描述同一个主钟。`--emit timing` 应列出这三个来源。

```sh
x=target/release/xumi
"$x" project examples/timing/xumi.toml --emit timing
"$x" project examples/timing/xumi.toml --matrix
```

| 配置 | LED 频率 | 每次翻转间隔 | 检查 |
| --- | ---: | ---: | --- |
| `board` | 2 Hz | 12,500,000 拍 | 复位和启动 |
| `fast` | 12.5 MHz | 2 拍 | 翻转、运行中复位、重新计数 |
| `every_edge` | 25 MHz | 1 拍 | 最小半周期 |

`CLK_HZ / (2 * BLINK_HZ)` 在编译期精确整除。设 `BLINK_HZ=3` 会报 `E_DIV`。把 [100 MHz 约束](board100.xumt) 直接交给本目录的 20 ns 设计会报 `E_TIMING_CONFLICT`；换用不固定周期的 [Blink](../blink/next.xum) 即可：

```sh
"$x" examples/blink/next.xum -P CLK_HZ=100000000 -P BLINK_HZ=2 \
    --timing examples/timing/board100.xumt --emit timing
```

## 层次与源位置

```sh
"$x" project examples/hierarchy/xumi.toml --matrix
"$x" project examples/hierarchy/xumi.toml --emit timing
"$x" project examples/mapping/xumi.toml --matrix
"$x" examples/mapping/TraceTop.xum --lib examples/mapping/TraceLane.xum \
    -P RIGHT_STEP=3 --emit netmap
```

- [Pair](../hierarchy/Pair.xum) 的两路计数器独立使能，位宽分别为 `W` 和 `2 * W`。`wrap` 用 1 位和 2 位观察回绕。这个示例的 [Lane](../hierarchy/Lane.xum) 限宽 64 位，设 `W=33` 可在 `Pair.wide` 看到 66 位超限诊断。
- [顶层](Pair.xumt)给出 10 ns 周期和 4 ns 下降沿，[子实例约束](wide.xumt)只指向 `Pair.wide`。
- [TraceTop](../mapping/TraceTop.xum) 的 `shared` 共用一份定义，`split` 将右路步长改成 3。查看 `paths`，右路变为 `TraceLane$STEP$3`。[两个相同加法和未使用的异或](../mapping/TraceLane.xum#L7)用于核对源码位置，综合器可以合并或删除这些逻辑。

## 无复位流水线与 SDC

```sh
"$x" project examples/stage10/xumi.toml --events
out=$(mktemp -d)
"$x" timing examples/stage10/xumi.toml --export-only --out "$out"
"$x" timing examples/stage10/xumi.toml --export-only --verify-report "$out/report.json"
```

[PipeAdd](../stage10/PipeAdd.xum) 在第二次上升沿才得到已知结果。[停钟向量](../stage10/hold.jsonl)第 5～8 行即使输入变化，输出仍为 30。`design.sdc` 包含 [10 ns 主钟](../stage10/p10.xumt)和[逐位端口预算](../stage10/ports.xumt)。这里只复核导出，未运行静态时序分析。
