# 时钟与存储

从技能根目录运行，`x` 为目标程序绝对路径。下面的[分频灯](../assets/blink/blink.xum)默认 50 MHz → 2 Hz，每 12,500,000 拍翻转，用 24 位计数器。短测只覆盖时钟参数为 8 Hz 的配置，含复位的五次沿后输出为 0、0、1、1、0。

```sh
"$x" assets/blink/blink.xum -P CLK_HZ=8 --sim assets/blink/eight_hz.jsonl
"$x" assets/blink/blink.xum --emit sv
"$x" assets/blink/blink.xum --timing assets/blink/board.xumt --emit timing
```

[板级约束](../assets/blink/board.xumt)用 `.xumt` 独立声明主钟，要求 `CLK_HZ` 与板频相同。默认配置应报告 20 ns；若给第三条命令也加 `-P CLK_HZ=8`，则应报 `E_TIMING_CONFLICT`。主钟检查不等于完成了器件时序分析。

用 `CLK_HZ / (2 * BLINK_HZ)` 算半周期。括号决定分母；常量 `/` 必须整除，不生成硬件除法器。确需取整用 `$floor_div` 或 `$ceil_div`。用比较结果作使能，不把翻转的 LED 当新时钟。`sync rising(clk) reset high(rst)` 中同步复位优先于普通更新；下降沿可写 `falling(clk)`。先声明 `reg`，局部 `let` 先定义后用，可与方程交错；保持需显式写 `next q = en ? d : q`。

```sh
"$x" assets/ram/masked_store.xum --sim assets/ram/masked_store.jsonl
"$x" assets/crossing/alarm_bridge.xum --events assets/crossing/alarm_bridge.jsonl
```

- [掩码 RAM](../assets/ram/masked_store.xum)：第 3 拍同址读写，`read_old` 返回 171，低半字写入后第 4 拍读出 166。停读保持，复位清读寄存器，不擦除 RAM。不要把未写存储当成零。若切到 `read_new`，同址结果及端口代价要重新验。
- [双钟报警](../assets/crossing/alarm_bridge.xum)：源域上升沿锁存报警，目标域下降沿同步。低有效异步断言，各域独立同步释放。事件 7 的同时沿仍采旧值，事件 12 灯亮，事件 13 无沿复位熄灭。这里同步的是持续电平；脉冲、跨域多位数据须改用握手或异步队列，不能逐位套 `sync_level`。
- `@period(20ns)` 是时序约束，不是仿真时钟发生器。具名域用 `@域名` 标注端口。多钟、异步复位、部分未知值按[显式事件](debug.md)验证。

## 用参考钟约束组合路径

以下电路没有采样沿。`clk` 只给输入、输出的时间预算提供参考，不增加寄存器。

```xumi
module io_reference[W: pos = 4](in clk: clock, in d: uint[W], out q: uint[W]) {
    timing {
        clock clk = period(10ns)
        input d relative rising(clk) min 0ps max 1ns
        output q relative rising(clk) min 0ps max 2ns
    }
    drive q = d
}
```

`--sim` 和默认工程测试给 `{"inputs":{"d":9},"expect":{"q":9}}` 即可。每个样本直接得到结果，`before` 始终为 `null`。多给 `clk` 或漏给 `d` 都会报 `E_VECTOR`。换成 `--events` 时仍须给全电平，例如 `{"inputs":{"clk":0,"d":9},"expect":{"q":9}}`。
