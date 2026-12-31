# 编译期整数除法：串口和存储页的第二轮对照

**计数周期需要精确整数，容量需要容纳最后一项。** 两种需求都只在展开时计算，不把读口、计数器或时钟信号交给除法。旧写法用 `exact_div`、`bits` 或让调用方预先计算尺寸，再传入对应参数。新写法让工程源码保留参数之间的关系。可从[原始输入与判据](../experiments/constant_math/domains/README.md)复测。

## 串口的舍入方向取决于速率约定

[8N1 发送器](../examples/uart/UartTx.xum)从两槽队列取字节；每个符号持续 DIV 个时钟周期。在[频率版](../experiments/constant_math/domains/uart.py)中，用两个正整数参数 CLK_HZ、BAUD 表示源时钟频率和目标波特率。下列三行各自代表一种选择，不在同一模块中重复声明。

| 约束 | DIV 的表达式 | CLK_HZ=13 Hz、BAUD=4 Bd 时 |
| --- | --- | --- |
| 要求精确 | `CLK_HZ / BAUD` | 无整数解，在 `/` 处报 `E_DIV` |
| 不得慢于要求 | `$floor_div(CLK_HZ, BAUD)` | 3 拍，实际 13/3 Bd |
| 不得快于要求 | `$ceil_div(CLK_HZ, BAUD)` | 4 拍，实际 13/4 Bd |

对实际通信须按对端允许的误差判断。上面的缩小配置刻意放大了差别，不代表对端能容忍这些偏差。向下取整版有 `where CLK_HZ >= BAUD`，因为不能让一个符号持续零拍。即使只有 1 拍，`uint[$bits(DIV - 1)]` 仍给相位寄存器留一位。

[独立时序模型](../experiments/stage7c/oracle.py)按绝对拍号预留完整的起始位、八个数据位、停止位。实际接收、停顿、满槽换入和复位取消都从队列和线上引脚判断。把每个符号延长一拍时，首帧 0x00 末端的低电平延迟结束。每位 1 拍时，ready_in 和 tx 同时出错，按端口顺序先报 ready_in。

## 从字节容量推导存储结构

[原版字节页](../experiments/constant_math/domains/bank/explicit.xum)让调用者同时传入容量 N、行宽 W 和行数 ROWS，再用上下两条约束确认末行恰好能够承载最后一个字节。[迁移版](../experiments/constant_math/domains/bank/__init__.py)去掉 ROWS 实参，在模块内部计算：

```xumi
const LANES = W / 8
const ROWS = $ceil_div(N, LANES)
const LAST = $floor_div(N - 1, LANES)
const PAD = (LANES * ROWS - N) * 8
```

参数和端口先于模块内常量解析，故行地址类型直接写作 `uint[$bits($floor_div(N - 1, W / 8))]`。例如 9 字节、每行 32 位时共 3 行，最后行号为 2，地址宽 2 位；末行仅低 8 位有效，高 24 位写零。未使用的地址编码 3 不写也不更新读出。此处 `/` 要求每行是整字节，31 位的请求必须拒绝。

[逐字节参考](../experiments/constant_math/domains/bank/oracle.py)只保存 N 个字节，覆盖容量小于一行、刚好填满、有尾项等情况。先完整写入，再逆序读回和遍历读写组合。同沿读写同址时返回旧字，暂停时保持输出。复位清空读输出，禁止写入并保留已写字节。故障清零末行，逆序首读即应报错。

## 实际生成了什么

[复测程序](../experiments/constant_math/domains/__main__.py)用 `fa7da514` 的程序跑原写法，用 `dcddd728` 编译器分别跑原写法和新写法。10 档各自的 4 份去注释产物在三组间逐字节相同。两版编译器都核对各自的 `netmap` 和四份交付文件。对每组原写法与新写法，硬件检查均先读双 RTL 和两级 RTLIL，再从生成的单元图断言不存在 `$div`、`$divfloor`、`$mod`、`$modfloor`。门级检查本身不能排除由基础门拼出的除法器，所以还用位宽和行数已手工给定的电路作逐字节对照。

每种写法的解释器共核对 1,399 拍、2,788 组沿前和沿后输出。首次同步复位前不比较。Icarus 直接回放两种 RTL，两级 RTLIL 则先经 Yosys 写成 Verilog 再回放；四种输出另经 `synth -flatten -noabc` 后重放。每档都注入一次错误，解释和上述八路回放均在独立判据指定的同一拍、相位和引脚出现首差。以下组合单元数分别按双 RTL、字级和门级 RTLIL 统计，触发器数在四路相同。原写法和新写法的综合成本均无变化。[全部结果](../experiments/constant_math/domains/results.json)含各路最长门级、观测数、错误实值与诊断。未测器件布局及物理速度。

| 参数 | 拍数 | 组合单元（双 RTL / 字级 / 门级） | 触发器位 | 故障首差（沿后） |
| --- | ---: | ---: | ---: | --- |
| UART，5/5 精确 | 77 | 75 / 75 / 77 | 32 | 12，ready_in |
| UART，12/4 精确 | 205 | 79 / 79 / 81 | 33 | 30，tx |
| UART，80/10 精确 | 525 | 83 / 83 / 85 | 34 | 75，tx |
| UART，13/4 向下 | 205 | 79 / 79 / 81 | 33 | 30，tx |
| UART，13/4 向上 | 269 | 79 / 79 / 81 | 33 | 39，tx |
| 页 N=1，W=8 | 13 | 6 / 7 / 15 | 16 | 3，q |
| 页 N=1，W=32 | 13 | 6 / 7 / 39 | 64 | 3，q |
| 页 N=6，W=24 | 16 | 29 / 29 / 28 | 72 | 4，q |
| 页 N=9，W=32 | 27 | 104 / 104 / 137 | 128 | 5，q |
| 页 N=14，W=24 | 49 | 132 / 132 / 180 | 144 | 7，q |

原程序拒绝 `/`（UartTx.xum:6:24）和 `$`（Page.xum:2:46），均报 `E_SYNTAX`。新程序中，13/4 精确速率、31/8 非整字节分别在 6:24、2:72 的 `/` 处报 `E_DIV`；仅前者可根据工程容差改用有方向的舍入。3/4 向下取得零拍，在 5:3 的频率关系处报 `E_CONSTRAINT`。空页 N=0 在 1:13 报 `E_PARAM`。原来的显式配置把 9 字节、32 位宽页的 ROWS 误填为 2 或 4，分别在 4:3 和 4:27 报 `E_CONSTRAINT`；新版省去该参数。迁移后串口精确版仍是 29 行，取整版从 28 增至 29 行；页控制从 18 增至 19 行。仅计顶层的非空非注释行，收益在于减少外部计算和参数联动。

## 修改参数到收到整段仿真的等待

用同一份 `dcddd728` 比较两份原写法（含同版重复）和一份新写法。[两项目](../experiments/constant_math/domains/measure.py)各用 102 组轮换顺序，每组每份独立打开 V1，连续四条请求。首次含程序启动，其后依次重复、切换参数、恢复。每条都重放完整轨迹，收到回复后再对照独立预期。串口精确 5/5→12/4 只重建顶层，复用 FIFO；页 9×32→14×24 重建顶层和 RAM。重复请求均复用计划，改参和恢复均重新建模。

以下为新写法的 P50 / P95（µs）。分别固定在 [CPU 9](../experiments/constant_math/domains/window1.json) 和 [CPU 14](../experiments/constant_math/domains/window2.json)，机器有其他并发工作，不据此作性能排名。中位数为中间两项平均，P95 取排序后第 97 项，原始时间单位 ns。三组中单个编译器的进程峰值最多 6,020 KiB。

| 工程 / CPU | 首次 | 重放 | 改参 | 恢复 |
| --- | ---: | ---: | ---: | ---: |
| UART / 9 | 945.1 / 1031.0 | 115.5 / 125.3 | 274.9 / 299.6 | 147.9 / 162.2 |
| UART / 14 | 914.9 / 950.9 | 112.5 / 123.4 | 270.9 / 289.0 | 146.0 / 153.8 |
| 页 / 9 | 819.8 / 881.0 | 68.8 / 73.3 | 134.2 / 141.1 | 106.9 / 114.1 |
| 页 / 14 | 823.4 / 870.9 | 68.9 / 73.1 | 134.8 / 147.7 | 107.0 / 114.9 |

两个窗口的 16 个位置均未超过同窗口两份原写法 P95 较大值的 1.05 倍。增幅最大的是 UART 改参：CPU 9 从 288.512 到 299.582 µs（+11.070 µs，+3.84%），CPU 14 从 282.601 到 289.033 µs（+6.432 µs，+2.28%）。这里比较的是同一程序的两种表达，不是两版编译器的整体性能。

## 从仓库根复测

预登记与原解 `f427e7fe`、`e51e9319`，迁移与首差判据 `b38dca31`、`ffc89bd6`，成本入口 `c2001791`。实测为 Linux x86-64、Rust 1.99.0、Python 3.14.4、Yosys 0.52、Icarus 12.0。从同一仓库导出两个修订的编译器，在仓库根运行当前实验。计时需 Linux，绑定到可用的两个逻辑 CPU。

```sh
set -eu
work=$(mktemp -d)
for rev in fa7da514 dcddd728; do
  mkdir "$work/$rev"
  git archive "$rev" Cargo.lock Cargo.toml build.rs src examples | tar -x -C "$work/$rev"
  cargo build --manifest-path "$work/$rev/Cargo.toml" --locked --release --bin xdl
done
old="$work/fa7da514/target/release/xdl"
new="$work/dcddd728/target/release/xdl"
python3 -m experiments.constant_math.domains "$old" "$new" > "$work/domains.json"
diff -u experiments/constant_math/domains/results.json "$work/domains.json"
taskset -c 9 python3 -m experiments.constant_math.domains.measure "$new" > "$work/window1.json"
taskset -c 14 python3 -m experiments.constant_math.domains.measure "$new" > "$work/window2.json"
```

## 同一源码更换编译器

另取两份相同的旧版调用作为参照，第三份只换开发版可执行文件。两版输入、独立预期、检查和阶段顺序完全相同。第一列为旧版，第二列为同版重复，第三列为候选。以下列出首次含启动和切换参数后的整段反馈时间 P50 / P95（µs）。[CPU 10](../experiments/constant_math/domains/compiler10.json) 与 [CPU 12](../experiments/constant_math/domains/compiler12.json) 各 102 组，保留重复与恢复请求。

| 操作 / CPU | 基线 | 同版重复 | 候选 |
| --- | ---: | ---: | ---: |
| UART 首次 / 10 | 884.376 / 932.261 | 883.779 / 936.989 | 896.202 / 973.598 |
| UART 首次 / 12 | 879.537 / 908.466 | 878.219 / 928.404 | 892.040 / 950.004 |
| UART 改参 / 10 | 268.354 / 279.284 | 267.106 / 281.639 | 268.805 / 277.421 |
| UART 改参 / 12 | 266.375 / 280.557 | 266.736 / 279.875 | 268.489 / 280.136 |
| RAM 首次 / 10 | 793.986 / 831.401 | 793.099 / 834.336 | 809.115 / 833.085 |
| RAM 首次 / 12 | 781.999 / 826.762 | 780.956 / 809.059 | 795.108 / 813.798 |
| RAM 改参 / 10 | 132.418 / 139.993 | 132.214 / 141.135 | 132.965 / 143.630 |
| RAM 改参 / 12 | 132.924 / 150.763 | 132.935 / 141.435 | 133.806 / 139.422 |

同窗两个旧版 P95 取较大值，16 个时间位置均未超过 5% 风险线。等待增幅最大的是 UART 首次运行，两窗分别多 36.609 和 21.600 µs（+3.91% 和 +2.33%）。四组峰值均不超过 6,008 KiB，所有回复与重建范围符合预期。本项只比较版本变化；新写法与旧写法的成本见上表。

```sh
for cpu in 10 12; do
    taskset -c "$cpu" python3 -m experiments.constant_math.domains.measure "$new" "$old" > "$work/compiler$cpu.json"
done
```
