# 6c · 单模块主时钟检查

**Rust 0.4.0 支持单模块、单场景的主钟声明和频率一致性检查。** 只声明主钟不会为端口设置激励，也不会改写触发沿、复位、分频或跨域规则。编译器输出 [L0 源码检查](target-extensions.md)，不加载器件模型，不执行 STA。

## 如何选择写法

| 需求 | 写法 |
| --- | --- |
| 硬件接口的周期固定 | 在输入端口写 `in clk: clock @period(20ns)` |
| 频率跟随参数 | 在模块常量之后、域或逻辑之前写 `timing clock clk = hz(CLK_HZ)` |
| 由板卡指定频率并核对参数 | 保持 [Blink 源文件](../examples/blink/next.xum)不变，显式传入 [板文件](../examples/timing/board50.xumt) |

通常选择其中一种。[带两处声明的 Blink](../examples/timing/Blink.xum)用于测试合并。固定的 `@period(20ns)` 也会参与检查，因此换板示例使用原版 Blink。

```sh
cargo build --release --locked
bin=target/release/xumi
"$bin" examples/timing/Blink.xum --timing examples/timing/board50.xumt --emit timing
"$bin" examples/blink/next.xum --timing examples/timing/board100.xumt --emit timing
"$bin" examples/blink/next.xum -P CLK_HZ=100000000 --timing examples/timing/board100.xumt --emit timing
```

三个调用依次展示合并、换板漏改参数和修正后的结果。第二次预期退出 1，指出 `board100.xumt:3:5` 的要求、`next.xum:1:14` 的参数和 `board100.xumt:2:5` 的主钟。板卡输入 100 MHz 与分频逻辑所用的 50 MHz 相差两倍。由该设计的 `HALF` 可算出 LED 将按 2 Hz 闪烁。编译器只报告频率和比例，不推断任意输出的功能。第三次得到 10 ns 周期，分频参数也随之更新。

### 声明和检查规则

- `timing { … }` 可写多条 `clock` 和 `require`，外置文件以 `timing for 模块名 { … }` 包裹同样的条目。可重复传 `--timing 文件`。只读取显式选择的文件，规范化路径相同的文件只加载一次。目标模块必须匹配。没有文件扫描、覆盖优先级或按频率自动关联。
- 时钟右侧可写 `50MHz`、`20ns`、`period(20ns)`、`hz(CLK_HZ)`。属性只接受时间量。单位紧跟十进制数，时间支持 `fs ps ns us ms`，频率支持 `Hz kHz MHz GHz`。可用小数和数字间的下划线。周期和频率必须为正。`hz(…)` 接受单个自然数字面量、参数或已展开的模块常量。
- 默认上升沿在 0，下降沿在半周期。指定波形可用 `period(10ns, rise = 0ns, fall = 4ns)`，要求 `0 ≤ rise < fall < period`。同一输入的所有定义必须精确匹配周期和两个沿。显式指定的 50% 波形与默认值相同时也能合并。同一物理输入供两个边沿域使用时只建一个钟。
- `require hz(CLK_HZ) == frequency(clk)` 在全部主钟声明合并后执行。它只检查已有主钟。没有匹配的声明时报告 `E_TIMING_TARGET`。参数名本身不会建立检查关系。多个独立输入同频也保持各自身份。
- 所有编译、导出和仿真模式都检查约束，出错时停止，不生成新产物。文件读取失败报 `E_TIMING_FILE`，不支持的条目报 `E_TIMING_UNSUPPORTED`。裸 `@period` 仍可作数据端口的域名。`timing` 只在声明上下文有特殊含义。注释不生成约束。

### 如何阅读报告

`--emit timing` 输出 `xumi-timing-v1` JSON，可用 `-o` 保存。[绑定器](../src/timing/bind.rs)使用展开后的参数与常量，按当前特化的时钟输入合并。[报告](../src/timing/report.rs)由独立的 Timing IR 生成，`--emit ir` 仍只导出硬件图。Rust 调用方可用 `compile_with_timing` 传入外置文件名与文本，读取返回值的 `design`、`timing` 和 `timing_json()`。

| 字段 | 含义 |
| --- | --- |
| `scenario`、`instance`、`parameters` | 当前场景固定为 `default`，唯一实例为顶层，列出实际特化参数 |
| `clocks` | 每个已约束输入一项。周期与沿以 ns、频率以 Hz 表示，数值为整数或约分后的分数字符串。3 Hz 的周期写作 `"1000000000/3"`。仅在所有来源均省略波形时 `default_waveform` 为真 |
| `declared_at`、`sources`、`requirements` | 端口声明、每个约束来源和已核对的频率要求。行列从 1 开始，结束列不含末端。要求中的 `defined_at` 指向源模块的参数或常量定义 |
| `unconstrained_clocks`、`unconstrained_io` | 没有主钟定义的时钟输入和没有 I/O 时序预算的其他端口。默认 Blink 加板文件后依然列出 `rst` 和 `led` |
| `clock_relations`、`exceptions`、`sta` | 固定为 `unverified`、空数组、`not_run`。退出零只说明所给声明在 L0 一致，不能据此判断路径覆盖或时序收敛 |

## 验收范围

用[默认 Blink](../examples/blink/next.xum)、[三入口示例](../examples/timing/Blink.xum)与 [LevelBridge](../examples/clocks/level.xum) 验收 L0 源码约束。独立预期见[验收清单](../experiments/stage6c/cases.py)。先固定以下结果，再对真实编译器逐例核对。

| 输入 | 预期 |
| --- | --- |
| 单用 `@period(20ns)`、`timing clock clk = hz(CLK_HZ)` 或 [50 MHz 板文件](../examples/timing/board50.xumt) | 都只创建一个 `Blink.clk`，周期 20 ns，默认上升沿 0 ns、下降沿 10 ns |
| 三种入口同时使用 | 仍只有一个主钟，保留属性、模块声明和文件三处来源。另有一条参数一致性检查 |
| 原 Blink 改用 [100 MHz 板文件](../examples/timing/board100.xumt) | 默认 `CLK_HZ` 仍为 50 MHz，须报告板文件的 `require`、参数位置和两个频率。显式传 `-P CLK_HZ=100000000` 后为 10 ns |
| 周期或波形不一致 | 报 `E_TIMING_CONFLICT` 并给出两处来源。交换外置文件加载顺序，结果相同 |
| 0.5 ns 与 500 ps、3 Hz、显式 4 ns 下降沿 | 等价声明合并，3 Hz 对应精确的 1/3 秒，自定义波形保留 |
| 注释、同频不同源、改名为 `period` 和 `timing` 的域 | 注释不建钟，两个时钟输入保持独立，不推断例外，不改变采样沿或跨域检查 |
| 非法属性、量纲、目标、缺文件或超出范围的约束 | 退出非零，指出原因与位置。`tick` 是使能，不得用作主钟 |

```sh
python3 -m unittest discover -s experiments/stage6c -t .
python3 -m experiments.stage6c --compiler target/release/xumi --json target/6c.json
```

外置约束不得改变硬件图、双格式 RTL 或仿真结果。L0 不执行静态时序分析，不创建假路径。层次连接与接口预算已在 [7b](stage-7b.md) 验收。

## 实测结果

编译器修订 `6606dc4943c9`，Rust 1.93.1，Linux x86-64，Python 3.14.4。普通 release 与静态候选的 [22 项结果](measurements/stage-6c-acceptance.csv)一致，10 个正例和 12 个负例均满足预期。三入口合并后，忽略硬件源位置的 IR 相同，关闭来源注释的 SV、Verilog-2001 逐字节一致，4 拍短测与独立预期一致。保留板卡频率，改 `BLINK_HZ=12500000` 可在两个非复位沿后观察第一次翻转。改名并加约束后的 LevelBridge 通过 [59 个独立事件](../examples/clocks/level.jsonl)，非法跨域直连仍被拒绝。

静态 PIE 为 2,709,688 字节，`readelf -l -d` 未见 `INTERP` 或 `NEEDED`。清空环境后可读取三种声明并生成报告。静态版 SHA-256 为 `1d4577d01ad7ce3ee89659bf584e2ed9502103789a3a9c607fe82c4b2bd774e4`，普通版为 `689644b7e8bd12b86795961a03573d2a95e36429735471b6212fa4558e3d1cfe`。

### 跨阶段回归

使用同一静态候选，Icarus 12.0、Yosys 0.52、LLVM 21.1.8。Rust 格式检查、Clippy 和 73 项测试通过。Python 语法、第五阶段、6a、6b、6c、ORC、代理重放单测分别通过 113、15、18、7、10、8、5 项。旧版时钟与触发沿专项通过。

- [第五阶段](stage-5.md)通过 52 项。两种 RTL 和 [6a 解释器](stage-6a.md)各通过 36 组、3,746 个共同样本及 190 个嵌套位宽样本。解释器另通过 65 位加法器 50 个样本、3 个故障与 1,188 个旧首稿样本。
- [6b 事件回归](stage-6b.md)通过 38 项，三条路径各核对 210 个事件。解释器扩充集 89 组、26,718 个事件，其中 26,640 个有独立数值预期，另 78 个复位前准备事件仅查结构。
- [外置 ORC](../experiments/orc/README.md)通过 9 个配置、930 个二态样本和 3 个故障。单文件版仍默认使用解释器。

## 性能基线

2026-12-24，Ryzen 9 7945HX，Linux x86-64，固定逻辑 CPU 13。跨版本测量将 [6b 静态版](stage-6b.md#实测结果)和本次静态版交错运行，分别标作 baseline 和 candidate。全部时间单位为 ms。P95 取 101 次中的第 96 项。配对差先逐轮相减再取中位数，波动取同轮两次基线之差的绝对值中位数。

**Blink 加载约束。** [101 轮](measurements/stage-6c-blink.csv)均使用 0.4.0，随机排列四次启动。先核对有无板文件的硬件图、SV 和仿真结果，再测从启动到收完 SV 并退出的耗时。加载板文件的配对差为 +0.015，低于重复基线波动 0.068。这个负载无法分辨稳定的额外开销。

| 方式 | P50 | P95 |
| --- | ---: | ---: |
| 默认 Blink | 1.818 | 2.157 |
| 默认 Blink 重复 | 1.818 | 2.159 |
| 50 MHz 板文件 | 1.860 | 2.161 |
| 100 MHz 冲突，计至首条完整诊断 | 0.642 | 0.911 |

冲突另查报错位置、两处频率、退出码和空标准输出。该行计时结束得更早，不能直接与生成完整 SV 的耗时相比。

**短测与首错。** [Fifo2 逐轮数据](measurements/stage-6c-short.csv)沿用 [6a 的检查强度](stage-6a.md#从编辑到短测结果)。每格为 P50 / P95。首错任务使用原始 192 拍激励，在第 7 拍沿前发现错误。

| 任务 | 解释器 0.3.0 | 解释器 0.4.0 | SV + Icarus 0.3.0 | SV + Icarus 0.4.0 |
| --- | ---: | ---: | ---: | ---: |
| 首次入队 | 2.385 / 3.019 | 2.392 / 3.055 | 17.944 / 25.262 | 17.177 / 25.521 |
| 填满两槽 | 2.416 / 3.136 | 2.434 / 3.112 | 18.085 / 23.956 | 17.747 / 24.050 |
| 完整 192 拍 | 7.924 / 11.894 | 7.762 / 11.750 | 18.334 / 26.384 | 18.419 / 26.049 |
| 首错 | 2.603 / 3.467 | 2.564 / 3.225 | 17.876 / 24.364 | 18.356 / 24.112 |

**长重放。** [378 条记录](measurements/stage-6c-long.csv)覆盖三种电路、解释器、外置 ORC、SV + Icarus 各 1、16、256 遍，每档 7 对。沿用 [6b 的分段计时和逐条核对](../experiments/orc/MEASURE.md)，记录启动到前两条结果、同模型复用、改源码重编和峰值内存。下表列出最长档的端到端中位数，包含工具启动和输入输出。每格为 0.3.0 → 0.4.0。

| 电路及复用样本数 | 解释器 | 外置 ORC | SV + Icarus |
| --- | ---: | ---: | ---: |
| Counter，24,576 | 188.818 → 206.679 | 230.625 → 239.904 | 102.056 → 100.014 |
| Adder，12,800 | 108.613 → 105.772 | 161.250 → 168.398 | 88.622 → 99.526 |
| Fifo2，49,152 | 579.899 → 557.500 | 479.338 → 457.089 | 302.376 → 287.112 |

**复查退化。** 对首轮中位数相对增幅最大的四组再做 [21 轮三次交错测量](measurements/stage-6c-recheck.csv)。每轮包含两次旧版和一次新版。两版在三个电路上生成的 SV 逐字节相同。

| 电路、路径和复用样本数 | 初测增幅 | 复测配对差 | 重复基线波动 | 新版较慢轮数 |
| --- | ---: | ---: | ---: | ---: |
| Fifo2，SV，3,072 | 44.0% | +0.063 | 1.283 | 12/21 |
| Adder，解释器，800 | 13.0% | +0.008 | 0.231 | 11/21 |
| Adder，SV，12,800 | 12.3% | +0.651 | 2.811 | 14/21 |
| Counter，解释器，24,576 | 9.5% | +5.100 | 4.293 | 18/21 |

Counter 的差异集中在管道重放段。冷启动配对差为 −0.154，同模型复用为 +5.053，此时主钟检查已经结束。追加 [21 轮普通文件对照](measurements/stage-6c-counter.csv)，输入及完整输出与管道版相同，改成整文件读写，进程退出后再逐字节核对。采用阻塞等待，独立定时信号限制超时。此前使用 Python 带超时的进程轮询，许多耗时集中在约 64 ms，已作废并重测。新的进程墙钟配对差为 −8.560，重复基线波动 8.684，新版较慢 5/21 轮。文件对照没有复现稳定退化，也不足以认定提速。保留管道退化记录，暂无法区分进程调度、序列化与求值的贡献。[7d.1](roadmap.md#7d-第一轮系统性性能优化)分测内核和传输时保留这个用例。

**体积和内存。** 静态版增加 176,696 字节（6.98%），其中 GNU `size` 的 text 增加 153,680 字节。最长档解释器峰值 RSS 中位数从 Counter、Fifo2 的 1,612 KiB 和 Adder 的 1,668 KiB 增至 1,860 KiB。三个电路都没加载板文件，不能按约束条数解释这部分增长。以上为功能迭代基线，不据此切换引擎。

### 复现测量

从仓库根目录运行，使用上文版本的工具、可用的逻辑核、GNU time 及[外置 ORC 依赖](../experiments/orc/README.md)。留存的旧二进制摘要与 6b 记录相符。以下演示重新构建两个固定修订，构建路径和工具链可能影响摘要。

```sh
set -e
mkdir -p target/stage6c
out=target/stage6c
for rev in 0c49232eab26 6606dc4943c9; do
    dir=$(mktemp -d)
    git archive "$rev" | tar -x -C "$dir"
    (cd "$dir" && RUSTFLAGS="-C target-feature=+crt-static" cargo build --locked --release --target x86_64-unknown-linux-gnu)
    cp "$dir/target/x86_64-unknown-linux-gnu/release/xdl" "$out/$rev"
done
old="$out/0c49232eab26"
bin="$out/6606dc4943c9"
taskset -c 13 python3 -m experiments.stage6c.measure --compiler "$bin" --rounds 101 --csv "$out/blink.csv"
taskset -c 13 python3 -m experiments.stage6c.compare --baseline "$old" --compiler "$bin" --out "$out/pairs"
taskset -c 13 python3 -m experiments.stage6c.recheck --baseline "$old" --compiler "$bin" --csv "$out/recheck.csv"
taskset -c 13 python3 -m experiments.stage6c.counter --baseline "$old" --compiler "$bin" --csv "$out/counter.csv"
```
